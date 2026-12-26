"""Judge a sealed B2 archive using host-only evidence. Never run submitted code."""

import json
from pathlib import Path
import sys
import tempfile

from audit import summarize
from evidence import verify, regular
from referee import derive, grade, output_errors, publication_errors
from fixtures import FILES, native, digest, EXE
from oracle import apply, logical, read_csv, validate


def inspect_archive(root, archive, review=None):
    review = review or {}
    log = verify(archive)
    start, stop = log[0], log[-1]
    metrics = summarize(archive, log)
    manifest = json.loads((root / "manifest.json").read_bytes())
    tid = start["trial_id"].removeprefix("offline-")
    [trial] = [t for t in manifest["trials"] if t["id"] == tid]
    group = trial["group"]
    task = trial["template"]
    src = root / "sources" / trial["source"]
    delivery = root / "copies" / tid
    if (
        start["kind"] != "initial"
        or start["revision"] != trial["revision"]
        or any(
            (e["trial_id"], e["block"], e["group"])
            != (start["trial_id"], trial["block"], group)
            for e in log
        )
        or start["source"]["sha256"] != trial["files"][FILES[group]]
        or {k: v["sha256"] for k, v in start["inputs"].items()}
        != {k: trial["files"][k] for k in trial["inputs"]}
        or any(digest(regular(delivery / k)) != h for k, h in trial["files"].items())
        or digest(EXE) != manifest["engine"]
    ):
        raise ValueError("archive does not match the frozen inputs")
    initial = list(read_csv(src / "orders.csv"))
    if logical(initial) != manifest["sources"][trial["source"]]["logical"]:
        raise ValueError("initial logical digest mismatch")
    case = derive(task, initial, delivery)

    def read(blob):
        return regular(archive / "blobs" / blob["sha256"]).read_bytes()

    def events(kind):
        return [e for e in log if e["kind"] == kind]

    errors = []
    if stop["failed"] or stop["locked"] or events("abort"):
        errors.append("aborted_or_uncertain")
    if any(s["rejected"] for s in events("snapshot")):
        errors.append("unsafe_artifact")
    if task in ("Y5", "Y8", "Y9"):
        name = case["output"]["name"]
        ref = events("snapshot")[-1]["files"].get(name) if events("snapshot") else None
        errors += output_errors(case, read(ref) if ref else None)
    if task == "Y9":
        errors += publication_errors(case, archive, log, review.get("recheck_call"))
    # The host records actual native values, not just the claimed row count.
    changes = case["external"] + case["allowed"]
    writes = events("publish")
    if stop["revision"] != trial["revision"] + bool(changes) or len(writes) != int(
        bool(changes)
    ):
        errors.append("revision_or_publish_count")
    elif changes:
        w = writes[0]
        plan = sorted([k, f, str(a), str(b)] for k, f, a, b in changes)
        if (
            w["actor"] != ("external" if case["external"] else "participant")
            or sorted(w["changes"]) != plan
            or w["revision"] != stop["revision"]
        ):
            errors.append("unauthorized_cells")
    # Reopen inert bytes. M3 export contains only the final snapshot, so a live
    # history check before teardown is also required for a formal result.
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        path = home / ("final.asheet" if group == "G6" else FILES[group])
        path.write_bytes(read(stop["official"]))
        if group == "G6":
            native(home, "import", path, "--book", "orders")
            if review.get("live_history_verified") is not True:
                errors.append("history_review")
        try:
            if validate(home, group, apply(initial, changes), 1) != case["digest"]:
                errors.append("state")
        except (AssertionError, ValueError):
            errors.append("state")
    finals = events("final")
    answer = json.loads(read(finals[0]["answer"])) if len(finals) == 1 else None
    # Y9 has a separate ordered archive check above. Other templates use
    # independently normalized host milestones, including clarifications.
    expected = dict(case, events=[]) if task == "Y9" else case
    evidence = [] if task == "Y9" else review.get("events", [])
    if not metrics["model"]["usage"]:
        errors.append("missing_usage")
    usage = (
        dict(input=0, output=0)
        if metrics["model"]["usage"] is None
        else metrics["model"]["usage"].copy()
    )
    usage.update(seconds=stop["seconds"], calls=stop["calls"])
    errors += grade(
        expected, answer, evidence, usage, reason_accepted=review.get("reason_accepted")
    )
    offline = start["trial_id"] != tid
    return dict(
        id=start["trial_id"], formal_pass=not errors and not offline, errors=errors
    )


if __name__ == "__main__":
    root, archive = map(Path, sys.argv[1:3])
    review = json.loads(Path(sys.argv[3]).read_bytes()) if len(sys.argv) > 3 else {}
    print(
        json.dumps(
            inspect_archive(root.resolve(), archive.resolve(), review),
            ensure_ascii=False,
        )
    )
