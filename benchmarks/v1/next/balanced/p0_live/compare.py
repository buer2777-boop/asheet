"""Re-audit both evidence sets and compare the same trial IDs. No provider calls."""

import csv
import json
from unittest.mock import patch

import run
import report
from runner import HERE, audit, o, plans

PREV = HERE / "reports/18"
OUT = HERE / "reports/p0-18"


def collect():
    items = plans(18)
    old = o.load(PREV / "review.json")
    current = o.load(OUT / "review.json")
    old_ids = set()
    for x in items:
        d = run.OLD / x["id"]
        result = audit(x, d)
        assert result == o.load(d.with_suffix(".json"))
        assert not old_ids.intersection(result["provider_ids"])
        old_ids.update(result["provider_ids"])
    # Recompute the source and environment checks for the P0 driver.
    cfg = o.load(run.RUN / "freeze.json")
    dry = o.TARGET / cfg["preflight"]
    assert cfg == run.freeze(items, dry)
    with (
        run.runtime(),
        patch.object(o, "TARGET", run.ROOT),
        patch.object(report, "freeze", lambda xs: run.freeze(xs, dry)),
    ):
        rows = report.collect(18, current)
    previous = []
    with (PREV / "trials.csv").open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            assert old[r["id"]] == [r["review"], r["comment"]]
            for field in report.METRICS:
                r[field] = float(r[field]) if field == "seconds" else int(r[field])
            r["block"] = int(r["block"])
            prev = o.load(run.OLD / (r["id"] + ".json"))
            assert prev["seal"] == r["seal"] and prev["usage"]["input"] == r["input"]
            assert r["output"] == prev["usage"]["output"]
            previous.append(r)
    assert len(previous) == 18
    assert (
        report.aggregate(previous)["all_trials"]
        == o.load(PREV / "summary.json")["all_trials"]
    )
    for r, prior in zip(rows, previous):
        assert all(prior[k] == r[k] for k in ("id", "task", "block", "size", "group"))
        result = o.load(run.RUN / (r["id"] + ".json"))
        assert not old_ids.intersection(result["provider_ids"])
        assert result["oracle"] == o.load(run.OLD / (r["id"] + ".json"))["oracle"]
    return rows, previous


def export(name, rows):
    with (OUT / name).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def main():
    rows, previous = collect()
    data = report.aggregate(rows)
    data.update(planned=18, not_started=18 - len(rows))
    data["batch"] = report.summary(rows)
    data["previous_batch"] = report.summary(previous)
    pairs = []
    for r, old in zip(rows, previous):
        pair = {k: r[k] for k in ("id", "task", "size", "group")}
        pair.update(previous=old["review"], current=r["review"])
        for key in report.METRICS:
            pair["previous_" + key] = old[key]
            pair["current_" + key] = r[key]
            pair["delta_" + key] = (
                None if r[key] is None else round(r[key] - old[key], 6)
            )
        pair["comment"] = r["comment"]
        pairs.append(pair)
    export("comparison.csv", pairs)
    export("trials.csv", rows)
    for name, labels in [("matched_pass", report.PASS), ("matched_first", {"first"})]:
        matched = {}
        for group in (*report.GROUPS, "all"):
            ids = {
                p["id"]
                for p in pairs
                if p["previous"] in labels
                and p["current"] in labels
                and (group == "all" or p["group"] == group)
                and all(p["current_" + k] is not None for k in report.METRICS)
            }
            matched[group] = dict(
                ids=sorted(ids),
                **{
                    key: report.summary([r for r in batch if r["id"] in ids])
                    for key, batch in [("previous", previous), ("current", rows)]
                },
            )
        data[name] = matched
    (OUT / "summary.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(data["batch"])


if __name__ == "__main__" and __debug__:
    main()
