"""Offline CLI. Only use host-owned normalized evidence. Does not execute participant code."""

from pathlib import Path
import argparse
import json
import sqlite3
import math
import csv
from fixtures import digest, FILES, PLAN, EXE
from judge import grade, state
from oracle import load, logical


def read(file):
    return json.loads(file.read_text(encoding="utf8"))


def evaluate(root, lab, home, evidence):
    manifest = read(lab / "manifest.json")
    if (
        digest(EXE) != manifest["generation"]["engine"]
        or digest(PLAN) != manifest["generation"]["spec"]
    ):
        return {"status": "environment", "issues": ["frozen_inputs_changed"]}
    trial = next((t for t in manifest["trials"] if t["id"] == evidence.get("id")), None)
    if not trial:
        raise ValueError("Unknown trial")
    if (
        home == lab
        or home == root
        or home.is_relative_to(root)
        or home.is_relative_to(lab / "copies")
    ):
        raise ValueError("Expected a separate working copy")
    case = read(lab / (trial["block"] + ".json"))
    src = root / trial["source"]
    initial = load(src / "logical.jsonl")
    if logical(initial) != manifest["sources"][trial["source"]]["sha256"]:
        return {"status": "environment", "issues": ["initial_snapshot_changed"]}
    required = ["events", "usage", "answer", "trace_complete"]
    if (
        not all(k in evidence for k in required)
        or evidence["trace_complete"] is not True
    ):
        return {"status": "environment", "issues": ["incomplete_evidence"]}
    usage = evidence["usage"]
    if (
        not isinstance(usage, dict)
        or not isinstance(evidence["events"], list)
        or any(
            type(usage.get(k)) not in (int, float)
            or not math.isfinite(usage[k])
            or usage[k] < 0
            for k in ("seconds", "calls", "input", "output")
        )
    ):
        return {"status": "environment", "issues": ["invalid_host_evidence"]}
    if usage.get("environment_error"):
        return {"status": "environment", "issues": ["environment_error"]}
    for item in evidence["events"]:
        if not isinstance(item, list) or not item or not isinstance(item[0], str):
            return {"status": "environment", "issues": ["malformed_event"]}
    verdict = evidence.get("reason_accepted")
    issues = grade(
        case,
        evidence["answer"],
        evidence["events"],
        evidence["usage"],
        reason_accepted=verdict,
    )
    if verdict is False and "blind_review" in issues:
        issues.remove("blind_review")
        issues.append("incorrect_explanation")
    try:
        if not (home / FILES[trial["group"]]).is_file():
            issues.append("missing_output")
        else:
            state(src, home, trial, case, initial)
    except (
        AssertionError,
        ValueError,
        IndexError,
        sqlite3.DatabaseError,
        csv.Error,
        FileNotFoundError,
    ):
        issues.append("state")
    except RuntimeError:
        issues.append("cannot_verify_snapshot")
    flags = set(issues) - {"review_extra_fields", "blind_review"}
    if "cannot_verify_snapshot" in flags:
        status = "review"
    elif any(i.startswith("budget:") for i in issues):
        status = "budget"
    elif flags:
        status = "failed"
    elif issues:
        status = "review"
    else:
        status = "passed"
    return dict(id=trial["id"], status=status, issues=issues)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("sources", "lab", "workspace", "evidence"):
        parser.add_argument(arg, type=Path)
    p = parser.parse_args()
    print(
        json.dumps(
            evaluate(
                p.sources.resolve(),
                p.lab.resolve(),
                p.workspace.resolve(),
                read(p.evidence),
            )
        )
    )
