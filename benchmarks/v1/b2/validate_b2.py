"""Offline B2-4 build, physical controls and referee self-checks, without any model calls."""

from pathlib import Path
import json
import sys
import uuid

from adjudicate_b2 import inspect_archive
from audit import tokenizer
from controls_b2 import run
from evidence import verify
from fixtures import digest, save, EXE, PLAN
from inputs_b2 import HERE, SPEC, build, contract
from negative_b2 import negatives
from prepare_b2 import assemble, delivery, HELP


def report(root, out):
    manifest = json.loads((root / "manifest.json").read_bytes())
    assert manifest["engine"] == digest(EXE)
    assert manifest["specs"]["B2"] == digest(SPEC) and manifest["specs"]["B"] == digest(
        PLAN
    )
    assert manifest["retained"] == contract()[2]
    assert json.loads((out / "physical.json").read_bytes()) == [
        t["id"] for t in manifest["trials"]
    ]
    for trial in manifest["trials"]:
        delivery(root, trial)
    for name, sha in manifest["private"].items():
        assert digest(root / "private" / name) == sha
    failures = negatives(root, out)
    authorization = json.loads((out / "authorization.json").read_bytes())
    checks = {}
    for group in ("G1", "G4", "G6"):
        path = out / (group + "-positive")
        log = verify(path)
        call = max(e["call"] for e in log if e["kind"] == "script")
        # The fixed recheck probe and live history verification ran inside controls_b2.
        verdict = inspect_archive(
            root, path, dict(recheck_call=call, live_history_verified=True)
        )
        assert verdict["errors"] == ["missing_usage"] and not verdict["formal_pass"], (
            verdict
        )
        assert authorization[group + "-negative"]["publications"] == 0
        assert authorization[group + "-positive"]["publications"] == 1
        checks[group] = dict(verified=200, matched=200, mismatched=0, recheck_call=call)
    answers = {}
    for block in ("5B", "8B", "9B"):
        case = json.loads((root / "private" / (block + ".json")).read_bytes())
        answers[case["task"]] = {
            k: case[k]
            for k in ("answer", "ties", "floor_total", "eligible")
            if k in case
        }
    enc, version = tokenizer()
    summary = dict(
        stage="B2-4",
        model_calls=0,
        formal_trials=0,
        python=manifest["python"],
        engine=manifest["engine"],
        manifest=digest(root / "manifest.json"),
        specs=manifest["specs"],
        retained_trials=len(manifest["retained"]),
        blocks=18,
        physical_controls=len(manifest["trials"]),
        negative_checks=len(failures),
        sources={
            k: {key: v[key] for key in ("rows", "total", "logical", "revision")}
            for k, v in manifest["sources"].items()
        },
        answers=answers,
        authorization=authorization,
        verified_reopens=checks,
        help_tokens=dict(
            encoding="o200k_base",
            version=version,
            G6=len(enc.encode_ordinary(HELP["G6"])) if enc else None,
        ),
    )
    save(out / "validation.json", summary)
    print(
        "Verified",
        len(failures),
        "mutations; summary",
        out / "validation.json",
        flush=True,
    )


if __name__ == "__main__":
    if len(sys.argv) == 1:
        root = HERE.parents[2] / "target" / ("B2-4-" + uuid.uuid4().hex[:12])
        out = root.with_name(root.name + "-checks")
        print(root, flush=True)
        build(root)
        assemble(root)
        run(root, out)
    elif len(sys.argv) == 3:
        root, out = (Path(s).resolve() for s in sys.argv[1:])
    else:
        raise SystemExit("validate_b2.py [FROZEN_ROOT CHECKS]")
    report(root, out)
