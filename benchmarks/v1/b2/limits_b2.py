"""Synthetic boundary tests only, in separate offline archives."""

import json
import sys
from pathlib import Path
from unittest.mock import patch
from simulate_b2 import Trial, setup, delivery
from evidence import verify
from audit import summarize
from fixtures import save
from referee import grade


def blocked(t, usage=None):
    before = t.calls
    try:
        t.act(dict(tool="reopen"), usage=usage)
    except TimeoutError:
        assert t.calls == before
        return
    raise AssertionError("action after budget")


def check(root, out):
    row = setup(root)[0]
    meta = delivery(root, row)
    out.mkdir()
    case = json.loads((root / "private/1A.json").read_bytes())
    final = dict(tool="final", answer=case["answer"])
    limits = dict(seconds=300, calls=20, input=250000, output=8000)
    assert not grade(case, case["answer"], [], limits)
    for field, v in limits.items():
        assert grade(case, case["answer"], [], limits | {field: v + 1}) == [
            "budget:" + field
        ]
    results = {}
    for tag in (
        "exact",
        "late_input",
        "late_output",
        "input",
        "output",
        "calls",
        "time",
    ):
        name = "offline-budget-" + tag
        path = out / name
        with Trial(path, **(meta | dict(trial_id=name))) as t:
            if tag == "calls":
                for _ in range(20):
                    t.act(dict(tool="reopen"))
                blocked(t)
                assert t.calls == 20
            elif tag == "time":
                assert t.deadline == t.started + 300
                with patch("host.time.monotonic", return_value=t.deadline):
                    blocked(t)
            else:
                first = dict(input=249999, output=7999, cached=240000, reasoning=7600)
                t.act(dict(tool="reopen"), usage=first)
                last = dict(
                    input=1 + int(tag == "late_input"),
                    output=1 + int(tag == "late_output"),
                    cached=0,
                    reasoning=0,
                )
                if tag in ("input", "output"):
                    last["output" if tag == "input" else "input"] = 0
                    blocked(t, last)
                else:
                    t.act(final, usage=last)
                blocked(t)
        log = verify(path)
        metrics = summarize(path, log)
        usage = metrics["model"]["usage"]
        if usage:
            assert usage == {k: v + last[k] for k, v in first.items()}
            if tag in ("input", "output"):
                assert log[-2]["kind"] == "budget" and t.calls == 1
            else:
                assert log[-2]["kind"] == "final" and log[-2][
                    "exceeded"
                ] == tag.startswith("late")
        assert not any(e["kind"] == "publish" for e in log)
        results[tag] = dict(calls=t.calls, synthetic_usage=usage)
        print(tag, flush=True)
    save(out / "limits.json", results)


if __name__ == "__main__":
    check(*(Path(s).resolve() for s in sys.argv[1:]))
