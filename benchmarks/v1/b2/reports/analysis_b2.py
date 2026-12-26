"""Calculate observed measures without imputing missing provider counters."""

from collections import Counter
import re
from records import tokens, DATA
from oracle import read_csv
from functools import lru_cache


@lru_cache(5)
def keys(src):
    return {r[0] for r in read_csv(DATA / "sources" / src / "orders.csv")}


def visible_data(r, entry):
    relevant = set("id quantity price d refunded revenue".split())
    relevant.update(
        {
            "X2": ["batch", "region", "channel"],
            "Y2": ["product", "region"],
            "Y4": ["batch", "region"],
        }.get(r.task, [])
    )
    targets = set(r.case["targets"])
    all_ids = keys(r.row["source"])
    covered = set()
    rows = Counter()
    fields = Counter()
    tallies = Counter()
    whole = partial = cumulative = unknown = unassigned = 0
    calls = []
    for i, text in r.result.items():
        tool = r.actions[i]["tool"]
        if tool == "ask":
            continue
        if i >= len(r.observed):
            continue
        raw_tokens = tokens(text)
        label = entry.get("outputs", {}).get(str(i))
        if label is None:
            label = "metadata" if tool in ("reopen", "publish", "export") else "mixed"
        tallies[label] += raw_tokens
        ids = re.findall(r"(?<![0-9])([0-9]{8})(?![0-9])", text)
        identified = [k for k in ids if k in all_ids]
        if label in ("rows", "mixed", "aggregate", "attachment"):
            if label != "attachment":
                rows.update(identified)
            if not identified:
                unassigned += len(text.encode())
            names = re.findall(
                r"""['"](id|product|region|price_cents|price|batch|quantity|refunded|d|channel|note|revenue|revenue_cents)['"]\s*:""",
                text,
            )
            if identified and names:
                fields.update(k.removesuffix("_cents") for k in names)
            if all_ids.issubset(identified):
                if all(
                    names.count(col) >= len(all_ids)
                    for col in "id product region channel batch quantity d refunded note".split()
                ) and names.count("price") + names.count("price_cents") >= len(all_ids):
                    whole += 1
                else:
                    partial += 1
            if not identified and len(text.encode()) >= len(all_ids) * 2:
                unknown += 1
            for k in identified:
                covered.add(k)
                if covered == all_ids:
                    cumulative += 1
                    covered.clear()
        calls.append(dict(call=i, kind=label, tokens=raw_tokens, keys=len(identified)))
    data = sum(tallies[k] for k in ("rows", "mixed", "aggregate", "attachment"))

    def ratio(counts, wanted):
        n = sum(counts.values())
        unused = sum(v for k, v in counts.items() if k not in wanted)
        return dict(count=n, irrelevant=unused, ratio=unused / n if n else None)

    return dict(
        calls=calls,
        tokens=data,
        classes=dict(tallies),
        keys=ratio(rows, targets),
        fields=ratio(fields, relevant),
        unattributed_bytes=unassigned,
        whole=whole if not unknown else None,
        partial=partial if not unknown else None,
        cumulative=cumulative if not unknown else None,
    )


def costs(r, entry, extra):
    failures = {e["call"] for e in r.events("return") if e["exit_code"]} | set(
        entry.get("errors", [])
    )
    failure = min(failures, default=None)
    first = extra["first_complete_call"] or entry.get("first")
    if first is not None:
        assert first <= r.stop["calls"] + 1
    recover = None
    if failure:
        end = entry.get("recovered")
        start = next(e for e in r.events("call") if e["call"] == failure)
        limit = end or r.stop["calls"]
        done = next((e["end_ns"] for e in r.events("return") if end == e["call"]), None)
        if done is None:
            done = r.log[0]["ns"] + r.stop["seconds"] * 1e9
        turns = [
            v["usage"]
            for v in r.observed
            if failure < v["turn"] <= (end or len(r.observed))
        ]
        recover = dict(
            first_error=failure,
            recovered=end,
            calls=limit - failure + 1,
            seconds=(done - start["ns"]) / 1e9,
            visible_tokens=sum(
                tokens(v) for i, v in r.result.items() if failure <= i <= limit
            ),
            additional_usage={
                k: sum(t[k] for t in turns)
                for k in ("input", "output", "cached", "reasoning")
            }
            if all(turns)
            else None,
        )
    return dict(
        calls_before_correct=first - 1 if first else None,
        recovery=recover,
        first_attempt=failure is None,
    )
