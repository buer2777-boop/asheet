"""Only the 18-row schedule can launch, after a matching sealed preflight."""

import time
import sys
from collections import Counter
from unittest.mock import patch
from office import (
    DRY,
    RUN,
    plans,
    config,
    load,
    session,
    clarify,
    strict_json,
    packed,
    verify,
    digest,
    CAP,
    EFFORT,
    materials,
    normalize,
    PREVIOUS,
)
from formal_b2 import decode
from fixtures import save
from simulate_b2 import PROBE
import terra_b2 as api


def probe(t, item, messages, case):
    def act(tool, **fields):
        a = dict(tool=tool, **fields)
        data = t.act(
            decode(packed(a), t.group), prompt=packed(messages), reply=packed(a)
        )
        result = strict_json(data)
        if tool == "ask":
            data = result = clarify(t, case, fields["report"])
        messages.extend([a, dict(result=data)])
        return result

    task = item["task"]

    def solve(stage):
        if stage in ("read", "check") and t.group == "G6":
            act("export")
        if task == "Z1":
            body = f"""
rows=load({t.group!r})
sums={{}}
for r in rows.values():
    k=r["channel"]
    sums[k]=sums.get(k,0)+r["value"]
print(json.dumps(dict(channels={{k:money(v) for k,v in sums.items()}},highest=sorted(k for k,v in sums.items() if v==max(sums.values())))))
"""
        else:
            body = f"\nprint(json.dumps(solve({task!r},{t.group!r},{stage!r})))"
        return act("python", code=PROBE + body)

    result = solve("read")
    if task == "Y2":
        assert len(result) == 2
        assert act("ask", report="你说的是东区还是西区那一笔？") == "西区那笔，请保存"
        result = solve("west")
    if task in ("X3", "Y2"):
        solve("save")
        if t.group != "G6":
            act("publish", revision=1)
        assert act("reopen")["revision"] == 2 and solve("check")["mismatched"] == 0
    if task != "Z1":
        result["status"] = "done"
    if task == "X2":
        result["ids"] = sorted(result["ids"])
    assert packed(result) == packed(case["answer"])
    act("final", answer="核对结果 " + packed(result).decode())
    return "final"


def available(counts):
    return all(counts[k] < v for k, v in CAP.items())


def saved_turn(item, data):
    old = PREVIOUS / item["id"]
    log = verify(old)
    assert not log[-1]["calls"] and not log[-1]["turns"]
    [event] = [e for e in log if e["kind"] == "provider"]
    assert (old / "blobs" / event["prompt"]["sha256"]).read_bytes() == data
    meta = load(old / "blobs" / event["record"]["sha256"])
    [text] = meta["messages"]
    assert api.counters(meta["meter"]["total"]) == event["usage"]
    a = normalize(text, item["group"])
    assert a["tool"] == "python" and a["code"] in strict_json(text).values()
    return a, text, event, meta, log[-1]["seconds"]


def play(t, item, messages, case, counts):
    if item["position"] <= 3:
        data = packed(messages)
        a, text, event, meta, spent = saved_turn(item, data)
        t.started -= spent
        t.deadline -= spent
        t.log.emit(
            "model",
            "provider",
            ordinal=1,
            record=t.log.blob(packed(meta)),
            usage=event["usage"],
            prompt=t.log.blob(data),
            wait_ns=event["wait_ns"],
            source="office18-v1",
        )
        result = t.act(
            a,
            usage=event["usage"],
            prompt=data,
            reply=text.encode(),
            wait_ns=event["wait_ns"],
        )
        messages.extend([a, dict(result=result)])
    while not t.answered:
        t.remaining()
        if t.calls >= 20 or t.usage["input"] >= 250000 or t.usage["output"] >= 8000:
            raise TimeoutError
        if not available(counts):
            return "batch_limit"
        data = packed(messages)
        meta = {}
        usage = None
        begin = time.monotonic_ns()
        with api.Server(t.deadline) as s:
            try:
                meta["settings"] = s.start()
                t.remaining()
                counts["turns"] += 1
                text, usage = s.generate(data, meta)
                assert meta["input_echo_verified"]
            finally:
                elapsed = time.monotonic_ns() - begin
                if usage:
                    counts.update(usage)
                t.log.emit(
                    "model",
                    "provider",
                    ordinal=t.turn + 1,
                    record=t.log.blob(packed(meta)),
                    usage=usage,
                    prompt=t.log.blob(data),
                    wait_ns=elapsed,
                )
            try:
                a = normalize(text, t.group)
            except (ValueError, TypeError, OverflowError, RecursionError):
                return "invalid_action"
            result = t.act(
                a, usage=usage, prompt=data, reply=text.encode(), wait_ns=elapsed
            )
        if a["tool"] == "ask":
            result = clarify(t, case, a["report"])
        messages.extend([a, dict(result=result)])
        if t.locked:
            return "environment"
    return "final"


def transport():
    return patch.multiple(
        api,
        EFFORT=EFFORT,
        CONFIG=[
            f"model_reasoning_effort='{EFFORT}'"
            if k.startswith("model_reasoning_effort=")
            else k
            for k in api.CONFIG
        ],
    )


def prepare(items, freeze):
    DRY.mkdir()
    results = []
    for i, item in enumerate(items):
        assert item["position"] == i + 1
        prompt, docs = materials(item)
        if i < 3:
            saved_turn(item, packed(prompt))
        assert all(
            k not in packed(prompt).decode()
            for k in ["B54", "OFF18", "oracle", "private/"]
        )
        r = session(item, DRY, probe, offline=True)
        assert not r["errors"] and r["requests"] == 0, r["errors"]
        results.append(r)
        print("offline", item["id"], item["task"], flush=True)
    for k in CAP:
        assert not available(Counter({k: CAP[k]}))
    assert available(Counter())
    with transport(), api.Server(time.monotonic() + 60) as server:
        assert server.start()["reasoningEffort"] == EFFORT
    save(DRY / "passed.json", dict(freeze=freeze, results=results))


def live(items, freeze):
    proof = load(DRY / "passed.json")
    assert proof["freeze"] == freeze and len(proof["results"]) == len(items) == 18
    for r, it in zip(proof["results"], items, strict=True):
        assert (
            it["id"] == r["id"]
            and not r["errors"]
            and digest(DRY / r["id"] / "seal.json") == r["seal"]
        )
        verify(DRY / r["id"])
    RUN.mkdir()
    save(RUN / "freeze.json", freeze)
    # Reserve one request for the interrupted server startup, even if it never sent.
    counts = Counter(turns=4)
    for it in items[:3]:
        counts.update(saved_turn(it, packed(materials(it)[0]))[2]["usage"])
    with transport():
        for it in items:
            if not available(counts):
                break
            print("start", it["id"], it["group"], it["task"], flush=True)
            r = session(it, RUN, lambda *args: play(*args, counts))
            save(RUN / (it["id"] + ".json"), r)
            print(
                "sealed", it["id"], r["reason"], r["errors"], dict(counts), flush=True
            )
            if r["reason"] in ("environment", "batch_limit") or any(
                e["kind"] == "provider" and e["usage"] is None
                for e in verify(RUN / it["id"])
            ):
                break
    save(RUN / "observed.json", dict(counts))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in (["--preflight"], ["--authorized-18"]):
        raise SystemExit("choose --preflight or --authorized-18")
    items = plans()
    (prepare if sys.argv[1] == "--preflight" else live)(items, config(items))
