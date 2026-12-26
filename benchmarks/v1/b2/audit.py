"""Inspect a B2-3 archive offline. Do not add child elapsed times to their parents."""

from collections import Counter
import json
from pathlib import Path
import sys
from unittest.mock import patch

from evidence import verify, visible


def tokenizer():
    try:
        import tiktoken

        # Cache misses must not initiate a download during offline verification.
        with patch("tiktoken.load.read_file", side_effect=FileNotFoundError):
            enc = tiktoken.get_encoding("o200k_base")
        return enc, tiktoken.__version__
    except (ImportError, FileNotFoundError):
        return None, None


def duration(events):
    spans = sorted((r["start_ns"], r["end_ns"]) for r in events)
    end = total = 0
    for a, b in spans:
        if b < a:
            raise ValueError("invalid interval")
        total += max(0, b - max(a, end))
        end = max(end, b)
    return total


def summarize(path, records=None):
    path = Path(path)
    if records is None:
        records = verify(path)

    def events(*kinds):
        return [r for r in records if r["kind"] in kinds]

    def read(ref):
        return (path / "blobs" / ref["sha256"]).read_bytes()

    enc, version = tokenizer()

    def tokens(data):
        return sum(len(enc.encode_ordinary(x.decode())) for x in data) if enc else None

    turns = events("turn")
    calls = events("call")
    scripts = events("script")
    requests = events("request")
    responses = events("response", "failure")
    results = events("return")
    if (
        [e["parent"] for e in responses] != [r["seq"] for r in requests]
        or [e["parent"] for e in events("return", "abort")] != [r["seq"] for r in calls]
        or len(calls) != records[-1]["calls"]
        or len(requests) != records[-1]["native"]
    ):
        raise ValueError("unpaired audit records")
    for e in results:
        text, cut = visible(read(e["raw"]))
        if text.encode() != read(e["visible"]) or cut != e["truncated_at"]:
            raise ValueError("visibility mismatch")
    for e in scripts:
        if not any(
            s["call"] == e["call"] and s["seq"] > e["seq"] for s in events("snapshot")
        ):
            raise ValueError("missing script snapshot")
    usage = None
    if turns and all(t["usage_complete"] for t in turns):
        usage = {
            k: sum(t["usage"][k] for t in turns)
            for k in ("input", "output", "cached", "reasoning")
        }
    direct = any(r["actor"] == "direct" for r in requests) or bool(events("export"))
    mode = (
        "mixed"
        if direct and scripts
        else "direct"
        if direct
        else "script"
        if scripts
        else None
    )
    return dict(
        trial_id=records[0]["trial_id"],
        tokenizer=dict(name="o200k_base" if enc else None, version=version),
        model=dict(
            turns=len(turns),
            usage=usage,
            wait_ns=sum(t["wait_ns"] for t in turns)
            if turns and all(t["wait_ns"] is not None for t in turns)
            else None,
        ),
        tool=dict(
            mode=mode,
            calls=len(calls),
            scripts=len(scripts),
            script_ns=duration(scripts),
            code_tokens=tokens(read(s["source"]) for s in scripts),
            parameter_tokens=tokens(
                read(t["action"])
                for t in turns
                if t["call"] is not None
                and json.loads(read(t["action"])).get("tool") != "python"
            ),
            raw_bytes=sum(e["raw"]["bytes"] for e in results),
            visible_bytes=sum(e["visible"]["bytes"] for e in results),
            visible_tokens=tokens(read(e["visible"]) for e in results),
            truncations=sum(e["truncated_at"] is not None for e in results),
            snapshots=len(events("snapshot")),
            aborted=len(events("abort")),
        ),
        engine=dict(
            requests=len(requests),
            operations=Counter(e["op"] for e in requests),
            sources=Counter(e["reason"] for e in requests),
            starts=len(events("start")),
            startup_ns=duration(events("start")),
            rtt_ns=duration(responses),
            tx=sum(e["tx"] for e in requests),
            rx=sum(e["raw"]["bytes"] for e in responses),
            errors=Counter(
                e["error"] for e in events("dispatch", "rejected") if e.get("error")
            ),
            scan_rows=None,
            engine_cpu_ns=None,
        ),
        publications=Counter(e["actor"] for e in events("publish")),
        audit_ns=records[-1]["audit_ns"],
        revision=records[-1]["revision"],
    )


if __name__ == "__main__":
    print(json.dumps(summarize(sys.argv[1]), ensure_ascii=False, indent=2))
