"""Replay a mock run without executing any recorded actions or calling a model."""

import sys
import tempfile
from pathlib import Path
from collections import Counter
from fixtures import ROOT, save, digest, COLUMNS
from adjudicate import read, evaluate
from trace import verify, replay
from oracle import logical, load
from control import get
from session_audit import shown
from transport import strict_json
from metrics import summarize


def check(folder, report):
    results = read(folder / "results.json")
    lab = ROOT / "target/B54-lab"
    sources = ROOT / "target/B54-v2"
    manifest = read(lab / "manifest.json")
    trials = {t["id"]: t for t in manifest["trials"]}
    assert len(results) == 27 and len(trials) == 54
    for t in trials.values():
        base = lab / "copies" / t["id"]
        assert {p.name: digest(p) for p in base.iterdir()} == t["assets"]
    summary = {}
    coverage = set()
    metrics = {}
    for name, result in results.items():
        path = folder / name
        log = path / "trace.jsonl"
        rows = verify(log)
        assert b"discarded-internal-test-marker" not in log.read_bytes()
        assert (
            result["status"] == result["expected"]
            and result["mode"] == rows[0]["mode"] == "mock"
        ), name
        assert read(path / "verdict.json") == {
            k: v for k, v in result.items() if k != "expected"
        }
        t = trials[result["id"]]
        if t["template"] not in coverage and name in [
            "query",
            "filter",
            "commit",
            "rounding",
            "clarify",
            "refuse",
            "batch",
            "shipping",
            "undo",
            "conflict",
            "anomaly",
            "closing",
        ]:
            assert result["status"] == "passed"
            coverage.add(t["template"])
        initial = load(sources / t["source"] / "logical.jsonl")
        expected = read(lab / (t["block"] + ".json"))
        evidence = replay(rows)
        evidence["reason_accepted"] = True  # fixed mock fixture only
        assert evidence == read(path / "evidence.json")
        assert rows[0]["id"] == t["id"] and rows[0]["task"] == t["template"]
        assert rows[0]["asset_hashes"] == t["assets"]
        stop = rows[-1]["stop"]
        assert stop == result["stop"]
        if stop == "final":
            verdict = evaluate(sources, lab, path / "state", evidence)
            assert verdict == {k: result[k] for k in ("id", "status", "issues")}
        else:
            assert result["issues"] == [stop]
            assert result["status"] == (
                stop if stop in ("budget", "environment") else "failed"
            )
        stats = summarize(rows, initial, expected)
        assert stats == read(path / "metrics.json")
        metrics[name] = stats
        assert rows[0]["initial"] == logical(initial)
        by = {r[0]: r for r in initial}
        actions = []
        for r in rows:
            if r["kind"] == "reply":
                reply = r
            if r["kind"] == "call":
                assert strict_json(reply["text"]) == r["action"]
                actions.append(r["action"]["tool"])
            if r["kind"] == "answer":
                assert strict_json(reply["text"]) == dict(
                    tool="finish", answer=r["value"]
                )
            if r["kind"] == "write":
                for k, f, before, after in r["patch"]:
                    i = COLUMNS.index(f)
                    assert by[k][i] == before
                    by[k][i] = after
                assert logical(initial) == r["after"]
            if r["kind"] == "result":
                assert shown(r["raw"], r["cut_bytes"] or 65536) == r["visible"]
        assert get(path / "state", t["group"]) == initial, name
        if name == "hidden":
            assert any("PermissionError" in r.get("raw", "") for r in rows)
        if name == "conflict":
            assert any("VERSION_CONFLICT" in r.get("raw", "") for r in rows)
        if name == "lost_ack":
            assert (
                sum(r["kind"] == "write" for r in rows) == 1
                and stats["receipt_lookups"] == 1
            )
            assert (
                sum(
                    r.get("action", {}).get("request", {}).get("op") == "commit"
                    for r in rows
                )
                == 1
            )
        if name in (
            "budget",
            "output_limit",
            "native_block",
            "missing_usage",
            "bad_json",
            "timeout",
        ):
            assert not actions
        if name == "early":
            assert result["stop"] == "unauthorized_write" and rows[-1]["revision"] == 2
        if name == "lost_reply":
            assert rows[-1]["revision"] == 2
        if name == "fake":
            assert set(result["issues"]) == {"state", "sequence"}
        summary[name] = dict(
            id=t["id"],
            group=t["group"],
            task=t["template"],
            expected=result["expected"],
            actual=result["status"],
            stop=result["stop"],
            calls=len(actions),
            turns=sum(r["kind"] == "prompt" for r in rows),
            writes=sum(r["kind"] == "write" for r in rows),
            sha256=digest(log),
        )
    assert len(coverage) == 12
    assert (
        metrics["recovery"]["repeat"] == 1
        and metrics["recovery"]["error_to_next_success"][0]["recovered"]
    )
    assert (
        metrics["truncation"]["truncated"] == 1
        and metrics["truncation"]["output_bytes"]
        > metrics["truncation"]["visible_bytes"]
    )
    assert (
        metrics["query"]["usage"]["input"] == 200
        and metrics["query"]["usage"]["output"] == 40
    )
    assert (
        metrics["query"]["usage"]["cached"] == 60
        and metrics["query"]["usage"]["reasoning"] == 10
    )
    assert metrics["query"]["calls_before_first_verified_result"] == 0
    assert metrics["anomaly"]["identified_rows"] == 17
    assert metrics["conflict"]["conflict_to_end_seconds"] > 0
    with tempfile.TemporaryDirectory() as d:
        log = folder / "commit/trace.jsonl"
        data = log.read_bytes().splitlines(keepends=True)
        copy = Path(d) / "trace.jsonl"
        copy.with_suffix(".seal").write_bytes(log.with_suffix(".seal").read_bytes())
        for changed in [
            data[:-1],
            data[:3] + data[4:],
            data[:2] + [data[2].replace(b"usage", b"forged")] + data[3:],
        ]:
            copy.write_bytes(b"".join(changed))
            try:
                verify(copy)
            except ValueError:
                pass
            else:
                raise AssertionError("invalid log accepted")
    save(
        report,
        dict(
            mode="mock",
            live_calls=0,
            formal_trials=0,
            templates=len(coverage),
            scenarios=len(results),
            tamper_checks=3,
            pristine_copies=54,
            outcomes=dict(Counter(s["actual"] for s in summary.values())),
            checks=summary,
        ),
    )


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
