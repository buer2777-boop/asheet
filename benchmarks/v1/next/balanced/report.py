"""Recheck sealed trials and summarize manually reviewed outcomes. No model calls."""

from runner import o, plans, audit, freeze
from collections import Counter
from pathlib import Path
from statistics import median
import csv
import sys
import json

GROUPS = ("G1", "G4", "G6")
PASS = {"first", "recovered"}
EXCLUDED = {"environment", "interrupted"}
METRICS = (
    "requests",
    "tools",
    "scripts",
    "input",
    "cached",
    "output",
    "reasoning",
    "total",
    "code",
    "seconds",
)


def total(rows, k):
    if not rows or any(r[k] is None for r in rows):
        return None
    return round(sum(r[k] for r in rows), 6)


def summary(rows):
    valid = [r for r in rows if r["review"] not in EXCLUDED]
    first = sum(r["review"] == "first" for r in valid)
    passed = sum(r["review"] in PASS for r in valid)
    return dict(
        n=len(rows),
        valid=len(valid),
        first=first,
        passed=passed,
        first_rate=first / len(valid) if valid else None,
        final_rate=passed / len(valid) if valid else None,
        first_all=first / len(rows) if rows else None,
        final_all=passed / len(rows) if rows else None,
        single_request=sum(r["requests"] == 1 and r["review"] in PASS for r in rows),
        requests_per_valid=total(valid, "requests") / len(valid) if valid else None,
        requests_per_pass=total(rows, "requests") / passed if passed else None,
        labels=dict(Counter(r["review"] for r in rows)),
        **{k: total(rows, k) for k in METRICS},
    )


def paired(rows, groups, first=False):
    by = {g: {} for g in groups}
    for r in rows:
        if r["group"] not in groups:
            continue
        if r["review"] not in PASS or (first and r["review"] != "first"):
            continue
        if any(r[k] is None for k in METRICS):
            continue
        group = by[r["group"]]
        assert r["block"] not in group
        group[r["block"]] = r
    keys = [k for k in by[groups[0]] if all(k in by[g] for g in groups)]
    result = dict(
        blocks=keys, groups={g: summary([by[g][k] for k in keys]) for g in groups}
    )

    def ratio(a, b, k):
        if a is None or b is None:
            return None
        if k == "seconds":
            return a / b if b else None
        return 1 - b / a if a else None

    for g in groups:
        if g == "G6":
            continue
        stats = {}
        for k in ("input", "output", "code", "total", "requests", "seconds"):
            values = [ratio(by[g][i][k], by["G6"][i][k], k) for i in keys]
            good = [v for v in values if v is not None]
            stats[k] = dict(
                n=len(good),
                median=median(good) if good else None,
                aggregate=ratio(result["groups"][g][k], result["groups"]["G6"][k], k),
            )
        result["vs_" + g] = stats
    return result


def aggregate(rows):
    return dict(
        all_trials={g: summary([r for r in rows if r["group"] == g]) for g in GROUPS},
        **{
            name: {
                "-".join(gs): paired(rows, gs, first)
                for gs in (("G1", "G6"), ("G4", "G6"), GROUPS)
            }
            for name, first in (("common_pass", False), ("common_first", True))
        },
    )


def collect(n, labels):
    items = plans(n)
    folder = o.TARGET / f"balanced-{n}"
    assert o.load(folder / "freeze.json") == freeze(items)
    rows = []
    ids = set()
    for item in items:
        key = item["id"]
        p = folder / key
        if not p.with_suffix(".json").exists():
            if p.exists():
                raise ValueError(f"unsealed {key}")
            break
        r = audit(item, p)
        assert r == o.load(p.with_suffix(".json"))
        assert not ids.intersection(r["provider_ids"])
        ids.update(r["provider_ids"])
        label, comment = labels[key]
        assert label in PASS | EXCLUDED | {"fail", "limit"} and comment.strip()
        if label in PASS:
            assert r["reason"] == "final" and not r["errors"] and r["answer"]
        if label == "first":
            assert not any(
                e["kind"] == "script" and e["exit_code"] for e in o.verify(p)
            )
        if "limit" in r["errors"]:
            assert label == "limit"
        if label == "environment":
            assert set(r["errors"]) & {"invalid_action", "environment", "missing_usage"}
        if label == "interrupted":
            assert r["reason"] == "batch_limit"
        usage = r["usage"] if len(r["provider_ids"]) == r["requests"] else {}
        tool = r["metrics"]["tool"]
        rows.append(
            dict(
                id=key,
                block=r["block"],
                task=r["task"],
                size=item["size"],
                group=r["group"],
                review=label,
                comment=comment,
                errors="|".join(r["errors"]),
                requests=r["requests"],
                tools=r["tools"],
                scripts=tool["scripts"],
                code=tool["code_tokens"],
                seconds=r["seconds"],
                **{k: usage.get(k) for k in ("input", "cached", "output", "reasoning")},
                total=usage["input"] + usage["output"] if usage else None,
                seal=r["seal"],
            )
        )
    assert rows and set(labels) == {r["id"] for r in rows}
    counts = o.load(folder / "observed.json")
    if all(r["input"] is not None for r in rows):
        assert counts["turns"] == len(ids) == total(rows, "requests")
        for k in ("input", "output", "cached", "reasoning"):
            assert total(rows, k) == counts[k]
    return rows


if __name__ == "__main__" and __debug__:
    n, review, out = sys.argv[1:]
    rows = collect(int(n), o.load(Path(review)))
    results = aggregate(rows)
    results["planned"] = int(n)
    results["not_started"] = int(n) - len(rows)
    folder = Path(out)
    folder.mkdir()
    with (folder / "trials.csv").open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    (folder / "summary.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8"
    )
