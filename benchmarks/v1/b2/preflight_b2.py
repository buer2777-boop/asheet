"""Collect offline checks only. This module has no model execution path."""

from pathlib import Path
from importlib.metadata import version
from collections import Counter
import json
import sys
import platform
import time
from simulate_b2 import HERE, setup, intro
from fixtures import digest, save, EXE
from evidence import verify, packed, digest as sha
from audit import tokenizer


def read(path):
    return json.loads(path.read_bytes())


def collect(root, checks, host, out, limits, incidents, replayed, dest):
    rows = setup(root)
    tested = read(checks / "validation.json")
    assert tested["manifest"] == digest(root / "manifest.json")
    assert tested["physical_controls"] == 54 and tested["negative_checks"] == 73
    assert len(read(checks / "negative.json")) == 73
    regression = read(host / "verification.json")
    assert set(regression) == {
        "stress",
        "G1",
        "G4",
        "G6",
        "paged",
        "faults",
        "conflict",
    }
    for tag, expected in regression.items():
        log = verify(host / tag)
        assert all(log[-1][k] == v for k, v in expected.items())
        if tag == "stress":
            ops = Counter(e["op"] for e in log if e["kind"] == "request")
            assert ops["preview"] == ops["cancel"] == 1000
    budget = read(limits / "limits.json")
    assert set(budget) == {
        "exact",
        "late_input",
        "late_output",
        "input",
        "output",
        "time",
        "calls",
    }
    for tag, item in budget.items():
        log = verify(limits / ("offline-budget-" + tag))
        assert log[-1]["calls"] == item["calls"]
    rejected = read(incidents / "incidents.json")
    assert rejected == dict(
        Y2_unauthorized_cells="FORBIDDEN",
        Y4_unauthorized_cells="FORBIDDEN",
        Y5_correct_answer_wrong_file=["row_count", "missing_usage"],
    )
    for task in ("Y2", "Y4", "Y5"):
        assert verify(incidents / task)[-1]["revision"] == 1
    summary = read(replayed / "summary.json")
    details = read(replayed / "details.json")
    assert summary["manifest"] == tested["manifest"] and summary["groups"] == dict(
        G1=18, G4=18, G6=18
    )
    assert summary["publications"] == dict(participant=21, external=3)
    assert (
        summary["offline_replays"] == 54
        and not summary["model_calls"]
        and not summary["formal_trials"]
    )
    assert summary["driver"] == digest(HERE / "simulate_b2.py") and summary[
        "probe"
    ] == digest(HERE / "probe_b2.py")
    assert len(details) == 54
    for row, result in zip(rows, details, strict=True):
        tid = row["id"]
        assert tid == result["id"] and result["position"] == row["position"]
        assert (
            result["seal"] == summary["seals"][tid] == digest(out / tid / "seal.json")
        )
        assert result["verdict"] == dict(
            id="offline-" + tid, formal_pass=False, errors=["missing_usage"]
        )
        assert result["metrics"]["model"]["usage"] is None
    enc, ver = tokenizer()
    assert enc and ver == tested["help_tokens"]["version"]
    repo = HERE.parents[2]
    files = [
        p
        for directory in (HERE, HERE.parent / "b54", repo / "python/asheet")
        for p in directory.glob("*.py")
    ]
    prompts = {row["id"]: sha(packed(intro(root, row))) for row in rows}
    config = dict(
        planned_model="gpt-6.1-terra",
        reasoning="high",
        provider_verified=False,
        context="full_visible_history",
        seconds=300,
        calls=20,
        input=250000,
        output=8000,
        visible_bytes=65536,
        script_bytes=65536,
        file_bytes=64 << 20,
        process_bytes=2 << 30,
        native_bytes=1 << 20,
        native_requests=100000,
    )
    env = dict(
        platform=platform.platform(),
        python=platform.python_version(),
        executable=digest(Path(sys.executable)),
        release=digest(EXE),
        clock=vars(time.get_clock_info("monotonic")),
        packages={k: version(k) for k in ("pywin32", "numpy", "pandas", "tiktoken")},
        tokenizer=enc.name,
    )
    assert env["python"] == tested["python"] and env["release"] == tested["engine"]
    save(
        dest,
        dict(
            **summary,
            formal_authorized=False,
            config=config,
            environment=env,
            specs=tested["specs"],
            sources={p.relative_to(repo).as_posix(): digest(p) for p in sorted(files)},
            prompt_hashes=prompts,
            details_sha256=digest(replayed / "details.json"),
            physical=tested["physical_controls"],
            negative=tested["negative_checks"],
            host_regression=regression,
            budget_controls=budget,
            incidents=rejected,
        ),
    )
    print("B2-6 offline checks passed", dest)


if __name__ == "__main__":
    collect(*(Path(p).resolve() for p in sys.argv[1:]))
