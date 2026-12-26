"""Offline regression against sealed link runs. Never send model requests."""

import json
from pathlib import Path
import sys
from unittest.mock import patch
from link_replay_b2 import replay, check_group
from terra_b2 import counters
from evidence import verify, packed
from fixtures import digest


def check(folder, failed):
    report = replay(folder)
    log = verify(failed / "G1")
    [event] = [e for e in log if e["kind"] == "provider_failure"]
    assert log[-1]["failed"] and log[-1]["calls"] == 0
    record = json.loads((failed / "G1/blobs" / event["record"]["sha256"]).read_bytes())
    assert record["status"] == "completed" and record["unexpected"] == ["userMessage"]
    meter = record["meter"]
    usage = counters(meter["last"])
    assert usage == counters(meter["total"])
    report["initial_failure"] = dict(
        archive=failed.name,
        seal=digest(failed / "G1/seal.json"),
        reason="input_echo_rejected",
        usage=usage,
        tool_calls=0,
    )
    report["all_provider_turns"] = report["link_turns"] + 1
    report["all_usage"] = {k: v + report["usage"][k] for k, v in usage.items()}
    # Verify semantic checks even with a structurally intact event stream.
    rejected = []
    for label in (
        "cached",
        "reasoning",
        "wait_ns",
        "reply",
        "prompt",
        "exit_code",
        "revision",
    ):
        records = verify(folder / "G1")
        turn = next(e for e in records if e["kind"] == "turn")
        if label in ("cached", "reasoning"):
            turn["usage"][label] += 1
        elif label in ("reply", "prompt"):
            turn[label] = turn["action"] if label == "prompt" else turn["prompt"]
        elif label == "wait_ns":
            turn[label] += 1
        elif label == "exit_code":
            next(e for e in records if e["kind"] == "script")[label] = 1
        else:
            records[-1]["revision"] = 2
        with patch("link_replay_b2.verify", return_value=records):
            try:
                check_group(folder, "G1", set())
            except AssertionError:
                rejected.append(label)
            else:
                raise AssertionError(label)
    good = meter["last"]
    for key, val in (
        ("cachedInputTokens", good["inputTokens"] + 1),
        ("reasoningOutputTokens", good["outputTokens"] + 1),
        ("totalTokens", 0),
        ("inputTokens", True),
        ("outputTokens", -1),
    ):
        try:
            counters(good | {key: val})
        except ValueError:
            rejected.append(key)
        else:
            raise AssertionError(key)
    assert len(rejected) == 12
    report["negative_checks"] = rejected
    return report


if __name__ == "__main__":
    report = check(*(Path(p).resolve() for p in sys.argv[1:]))
    print(json.dumps(json.loads(packed(report)), indent=2, ensure_ascii=False))
