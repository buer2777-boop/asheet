"""Offline BAL18-12 sensitivity analysis. No provider calls or execution of recorded code."""

import ast
import csv
import json
import re
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import tiktoken

HERE = Path(__file__).resolve().parent
TRIAL = HERE.parents[5] / "target/balanced-18/BAL18-12"
ENC = tiktoken.get_encoding("o200k_base")


def count(text):
    return len(ENC.encode_ordinary(text))


def packed(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def read(ref):
    data = (TRIAL / "blobs" / ref["sha256"]).read_bytes()
    assert sha256(data).hexdigest() == ref["sha256"] and len(data) == ref["bytes"]
    return data.decode()


def cap(text, limit):
    marker = "\n[truncated]"
    return text.encode()[: limit - len(marker)].decode("utf8", "ignore") + marker


def main():
    with (HERE / "trials.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    trial = next(r for r in rows if r["id"] == TRIAL.name)
    assert sha256((TRIAL / "seal.json").read_bytes()).hexdigest() == trial["seal"]
    events = [
        json.loads(line) for line in (TRIAL / "events.jsonl").read_bytes().splitlines()
    ]
    providers = [e for e in events if e["kind"] == "provider"]
    first, second = [e for e in events if e["kind"] == "return"]
    full = read(first["raw"])
    shown = read(first["visible"])
    assert cap(full, 65536) == shown
    prompts = [read(e["prompt"]) for e in providers]
    history = json.loads(prompts[-1])
    assert [packed(history[:n]) for n in (1, 3, 5)] == prompts
    assert history[2]["result"] == shown and history[4]["result"] == read(
        second["visible"]
    )
    for e, prompt in zip(providers, prompts, strict=True):
        print(
            e["ordinal"], e["usage"], count(prompt), e["usage"]["input"] - count(prompt)
        )
    print("visible", count(shown), count(read(second["visible"])))
    lines = full.splitlines()
    records = [
        ast.literal_eval(re.sub(r"Decimal\(('[-.0-9]+')\)", r"\1", line))
        for line in lines[1:]
    ]
    assert len(records) == len({r["id"] for r in records}) == 10000
    fields = ["region", "channel", "batch"]
    enums = {k: sorted({r[k] for r in records}) for k in fields}
    candidates = [
        r
        for r in records
        if r["region"] == "东"
        and r["batch"] == "春季"
        and r["channel"] == "门店"
        and not r["refunded"]
    ]
    hits = sorted(
        (r["id"], Decimal(r["revenue"]))
        for r in candidates
        if Decimal(r["revenue"]) >= 500
    )
    print(enums, len(candidates), hits, sum(v for _, v in hits))
    assert [k for k, _ in hits] == ["00386421", "00823147", "00908452", "00971326"]
    assert sum(v for _, v in hits) == 2780
    total = int(trial["total"])
    assert sum(e["usage"]["input"] + e["usage"]["output"] for e in providers) == total
    group = sum(int(r["total"]) for r in rows if r["group"] == "G6")
    batch = sum(int(r["total"]) for r in rows)
    common = group - int(next(r["total"] for r in rows if r["id"] == "BAL18-16"))
    print("scenario,delta2,delta3,trial,group,common,batch")
    for label, replacement in [
        ("empty", ""),
        ("4KiB", cap(full, 4096)),
        ("enums", packed(enums) + "\r\n"),
    ]:
        alt = history.copy()
        alt[2] = {"result": replacement}
        deltas = [count(prompts[j]) - count(packed(alt[: 2 * j + 1])) for j in (1, 2)]
        print(
            label,
            *deltas,
            *(n - sum(deltas) for n in (total, group, common, batch)),
            sep=",",
        )


if __name__ == "__main__":
    main()
