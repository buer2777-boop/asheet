"""Read-only review of the contiguous sealed prefix, including stopped runs."""

from records import Record, completed, OUT, DATA, ROWS, FREEZE, load, save_json, digest
from review import decide
from analysis_b2 import visible_data, costs
from pathlib import Path
from collections import Counter
import csv
import sys


def run(dest, blind, notes):
    sealed = completed()
    assert sealed and sealed == ROWS[: len(sealed)]
    assert digest(DATA / "manifest.json") == FREEZE["manifest"]
    for f, h in FREEZE["sources"].items():
        assert digest(OUT.parents[1] / f) == h
    dest.mkdir()
    seen = set()
    rows = []
    last = 0
    for row in sealed:
        r = Record(row)
        assert last < r.log[0]["ns"]
        last = r.stop["ns"]
        for uid in r.session_ids:
            assert uid not in seen
            seen.add(uid)
        result = decide(r, blind, notes)
        entry = result["evidence"]
        x = r.extra()
        data = visible_data(r, entry)
        op = costs(r, entry, x)
        metrics = r.metrics
        failure = result["status"] != "通过"
        usable = result["status"] != "环境故障"
        success_claim = isinstance(r.answer, dict) and r.answer.get("status") == "done"
        flags = dict(
            valid=usable,
            success_claim=success_claim,
            silent_error=usable
            and failure
            and success_claim
            and result["status"] == "业务失败",
            non_target_write="unauthorized_cells" in result["errors"],
            first_success=not failure and op["first_attempt"],
            autonomous=not failure and not x["interventions"],
        )
        cost = r.usage or {}
        info = dict(
            id=r.id,
            position=row["position"],
            block=row["block"],
            group=row["group"],
            size=row["size"],
            template=r.task,
            status=result["status"],
            errors="|".join(result["errors"]),
            seconds=r.stop["seconds"],
            initialization_s=x["initialization_ns"] / 1e9,
            wait_s=sum(e["wait_ns"] for e in x["provider"]) / 1e9,
            usage_complete=x["complete"],
            **{k: cost.get(k) for k in ("input", "cached", "output", "reasoning")},
            turns=len(r.observed),
            calls=r.stop["calls"],
            scripts=x["script_count"],
            mode=metrics["tool"]["mode"],
            code=metrics["tool"]["code_tokens"],
            parameters=metrics["tool"]["parameter_tokens"],
            tool_help=x["tool_help_tokens"],
            visible=metrics["tool"]["visible_tokens"],
            data=data["tokens"],
            raw_bytes=metrics["tool"]["raw_bytes"],
            visible_bytes=metrics["tool"]["visible_bytes"],
            native=metrics["engine"]["requests"],
            truncations=metrics["tool"]["truncations"],
            publish=metrics["publications"].get("participant", 0),
            external=metrics["publications"].get("external", 0),
            extra_user=x["interventions"],
            before_correct=op["calls_before_correct"],
            **flags,
        )
        save_json(
            dest / (r.id + ".json"),
            dict(
                summary=info,
                judgment=result,
                answer=r.answer,
                metrics=metrics,
                extra=x,
                data=data,
                operations=op,
                seal=r.done["seal"],
                freeze=digest(OUT / "freeze.json"),
            ),
        )
        rows.append(info)
        print(row["position"], r.id, result["status"], result["errors"], flush=True)
    with (dest / "trials.csv").open("x", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)
    summary = dict(
        freeze=digest(OUT / "freeze.json"),
        trials=len(rows),
        statuses=Counter(t["status"] for t in rows),
        complete=sum(t["usage_complete"] for t in rows),
        totals={
            k: sum(t[k] or 0 for t in rows)
            for k in (
                "input",
                "cached",
                "output",
                "reasoning",
                "turns",
                "calls",
                "scripts",
                "seconds",
                "publish",
                "external",
            )
        },
        digests={p.name: digest(p) for p in sorted(dest.iterdir())},
    )
    save_json(dest / "summary.json", summary)
    print(summary["statuses"], summary["totals"])


if __name__ == "__main__":
    run(Path(sys.argv[1]), load(OUT / "blind.json"), load(OUT / "notes.json"))
