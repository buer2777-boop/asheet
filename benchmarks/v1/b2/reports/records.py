"""Post-run evidence reader. Does not call a model or run submitted code."""

import sys
from pathlib import Path
from collections import Counter
import json
import ast

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from formal_b2 import (
    OUT,
    DATA,
    prompt,
    packed,
    load,
    verify,
    case_for,
    counters,
    digest,
    sha,
    strict_json,
    summarize,
    tokenizer,
    OTHER,
)
from referee import output_errors

FREEZE = load(OUT / "freeze.json")
ROWS = sorted(load(DATA / "manifest.json")["trials"], key=lambda r: r["position"])
ENC, _ = tokenizer()


def tokens(text):
    return len(ENC.encode_ordinary(text))


def save_json(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )


def norm(code):
    try:
        return ast.dump(ast.parse(code))
    except (SyntaxError, ValueError, RecursionError):
        return code


class Record:
    def __init__(self, row):
        self.row = row
        self.id = row["id"]
        self.path = OUT / self.id
        self.done = load(OUT / (self.id + ".json"))
        self.case = case_for(row)
        self.task = row["template"]
        self.log = verify(self.path)
        self.stop = self.log[-1]
        self.metrics = summarize(self.path, self.log)
        assert self.metrics == load(self.path / "metrics.json")
        assert self.done["seal"] == digest(self.path / "seal.json")
        assert all(
            e["trial_id"] == self.id
            and e["group"] == row["group"]
            and e["block"] == row["block"]
            for e in self.log
        )
        self.actions = {
            e["turn"]: strict_json(self.read(e["action"])) for e in self.events("turn")
        }
        self.answer = (
            strict_json(self.read(self.events("final")[0]["answer"]))
            if self.events("final")
            else None
        )
        self.result = {
            e["call"]: self.read(e["visible"]).decode() for e in self.events("return")
        }
        self.session_ids = []
        self.check()

    def events(self, kind):
        return [e for e in self.log if e["kind"] == kind]

    def read(self, ref):
        return (self.path / "blobs" / ref["sha256"]).read_bytes()

    def check(self):
        messages = prompt(self.row)
        spec = FREEZE["order"][self.row["position"] - 1]
        assert sha(packed(messages)) == spec["prompt"] and self.id == spec["id"]
        turns = self.events("turn")
        counts = Counter()
        self.observed = []
        for n, event in enumerate(self.events("provider"), 1):
            data = self.read(event["input_ref"])
            assert event["ordinal"] == n and packed(messages) == data
            rec = strict_json(self.read(event["record"]))
            if rec.get("settings"):
                assert rec["settings"] == FREEZE["settings"]
            usage = None
            if "meter" in rec:
                usage = counters(rec["meter"]["total"])
                assert usage == counters(rec["meter"]["last"])
                counts.update(usage)
            self.observed.append(
                dict(
                    turn=n,
                    usage=usage,
                    wait_ns=event["wait_ns"],
                    thread=rec.get("thread"),
                    provider_turn=rec.get("provider_turn"),
                )
            )
            if n > len(turns):
                assert self.done["reason"] != "final"
                break
            assert (
                rec["input_echo_verified"]
                and rec["status"] == "completed"
                and not rec["unexpected"]
            )
            self.session_ids.extend([rec["thread"], rec["provider_turn"]])
            t = turns[n - 1]
            assert (
                t["turn"] == n
                and t["usage"] == usage
                and t["wait_ns"] == event["wait_ns"]
            )
            assert self.read(t["prompt"]) == data and rec["messages"] == [
                self.read(t["reply"]).decode()
            ]
            a = self.actions[n]
            assert packed(strict_json(rec["messages"][0])) == packed(a)
            if a["tool"] == "final":
                assert self.answer == a["answer"] and n == len(turns)
            elif n in self.result:
                raw = self.result[n]
                if a["tool"] == "ask":
                    [raw] = [e["text"] for e in self.events("user") if e["turn"] == n]
                if a["tool"] == "python":
                    [source] = [
                        s["source"] for s in self.events("script") if s["call"] == n
                    ]
                    assert self.read(source) == a["code"].encode()
                messages.extend([a, dict(result=raw)])
        self.usage = dict(counts) if counts else None
        if self.done["reason"] == "final":
            assert self.usage == self.metrics["model"]["usage"] == self.done["usage"]
            assert len(self.observed) == len(turns)

    def output_history(self):
        items = []
        if "output" in self.case:
            name = self.case["output"]["name"]
            for e in self.events("snapshot"):
                f = e["files"].get(name)
                if f:
                    data = self.read(f)
                    items.append(
                        dict(
                            call=e["call"],
                            name=name,
                            **f,
                            rows=len(data.splitlines()) - 1,
                            errors=output_errors(self.case, data),
                        )
                    )
        return items

    def extra(self):
        tools = self.metrics["tool"]
        header = prompt(self.row)[0]
        rules = header["rules"].splitlines(keepends=True)
        notices = [u["text"] for u in self.events("user")]
        repeats = 0
        queries = set()
        for e in self.events("call"):
            action = self.actions[e["turn"]]
            if action["tool"] == "python":
                q = (e["revision"], norm(action.get("code", "")))
            elif action["tool"] == "asheet" and action["request"].get("op") in (
                "read",
                "find",
                "head",
                "describe",
                "history",
                "explain",
            ):
                q = (
                    e["revision"],
                    packed(
                        {k: v for k, v in action["request"].items() if k != "requestId"}
                    ),
                )
            else:
                continue
            repeats += int(q in queries)
            queries.add(q)
        output = self.output_history()
        first = next((o["call"] for o in output if not o["errors"]), None)
        items = {"Y5": 1000, "Y8": 1000, "Y9": 200}.get(self.task)
        spans = sum(
            e["end_ns"] - e["start_ns"]
            for e in self.events("script")
            if first and e["call"] <= first
        )
        cost = None
        if self.task == "Y7" and self.events("publish"):
            pub = self.events("publish")[0]
            cost = dict(
                seconds=(self.events("final")[0]["ns"] - pub["ns"]) / 1e9
                if self.answer
                else None,
                calls=self.stop["calls"] - pub["call"],
                visible_tokens=sum(
                    tokens(v) for i, v in self.result.items() if i > pub["call"]
                ),
            )
        return dict(
            initialization_ns=self.log[0]["initialization_ns"],
            provider=self.observed,
            usage=self.usage,
            complete=all(u["usage"] for u in self.observed),
            tool_help_tokens=tokens(packed(header["tools"]).decode())
            + tokens(rules[2]),
            system_tokens=tokens(header["system"])
            + tokens(FREEZE["transport"]["base_instructions"]),
            rules_tokens=tokens("".join(rules[:2])),
            task_tokens=tokens(header["task"]),
            user_tokens=sum(map(tokens, notices)),
            interventions=notices.count(OTHER),
            repeated_actions=repeats,
            output_history=output,
            business_items=items,
            first_complete_call=first,
            items_per_script_second=items * 1e9 / spans if spans else None,
            conflict_recovery=cost,
            visible=[
                dict(
                    call=n,
                    tool=self.actions[n]["tool"],
                    tokens=tokens(v),
                    size=len(v.encode()),
                )
                for n, v in self.result.items()
            ],
            script_count=tools["scripts"],
        )


def completed():
    return [r for r in ROWS if (OUT / (r["id"] + ".json")).exists()]


if __name__ == "__main__":
    for r in completed():
        if sys.argv[1:] and r["id"][-2:] not in sys.argv[1:]:
            continue
        x = Record(r)
        print(
            x.id,
            x.task,
            x.done["reason"],
            x.stop["calls"],
            load(x.path / "initial-judge.json")["errors"],
        )
        if sys.argv[1:]:
            for n, v in x.result.items():
                print(n, x.actions[n]["tool"], v[:220])
