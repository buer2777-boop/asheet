"""Validate artifacts and calculate corpus sizes offline. No inference."""

from pathlib import Path
from collections import Counter
import sys
import json
import sqlite3
import platform
from importlib.metadata import version
import tiktoken
from fixtures import digest, FILES, EXE, PLAN, GROUPS, HERE, save
from judge import grade
from oracle import load, apply, logical, revenue, total, money


def read(p):
    return json.loads(p.read_text(encoding="utf8"))


def audit(root, lab, proof, out):
    manifest = read(lab / "manifest.json")
    assert (
        digest(PLAN) == manifest["generation"]["spec"]
        and digest(EXE) == manifest["generation"]["engine"]
    )
    codec = tiktoken.get_encoding("o200k_base")
    datasets = {}
    for name, m in manifest["sources"].items():
        src = root / name
        data = load(src / "logical.jsonl")
        assert logical(data) == m["sha256"]
        for i, v in zip(data, load(lab / (name + "-revenues.jsonl")), strict=True):
            assert [i[0], revenue(i)] == v
        for g in GROUPS:
            assert digest(src / FILES[g]) == m["files"][g]
        sizes = dict(m)
        sizes["total"] = money(total(data))
        sizes["csv_tokens"] = len(
            codec.encode_ordinary((src / "orders.csv").read_text(encoding="utf8"))
        )
        datasets[name] = sizes
    trials = manifest["trials"]
    assert Counter((t["size"], t["group"]) for t in trials) == Counter(
        {(s, g): 6 for s in "SML" for g in GROUPS}
    )
    controls = []
    failures = Counter()
    probes = Counter()
    for t in trials:
        n = t["id"]
        work = lab / "copies" / n
        assert t["assets"] == {p.name: digest(p) for p in work.iterdir()}
        assert (
            t["assets"][FILES[t["group"]]] == datasets[t["source"]]["files"][t["group"]]
        )
        result = read(proof / (n + ".json"))
        case = read(lab / (t["block"] + ".json"))
        assert result["id"] == n and result["state"] == "verified"
        assert not grade(
            case,
            result["answer"],
            result["events"],
            dict(seconds=0, calls=0, input=0, output=0),
            reason_accepted=True,
        )
        assert case["initial"] == datasets[t["source"]]["total"]
        usage = dict(seconds=1, calls=1, input=1, output=1)

        def must_fail(label, answer, events, expected, approved=True):
            issues = grade(case, answer, events, usage, reason_accepted=approved)
            assert expected in issues, (n, label, issues)
            probes[label] += 1

        a, e = result["answer"], result["events"]
        for field in ["revenue", "delta", "total", "after"]:
            if field in a:
                must_fail(
                    "wrong " + field,
                    {**a, field: "-999999999.99"},
                    e,
                    "answer:" + field,
                )
        if "reason" in a:
            must_fail("missing explanation", {**a, "reason": ""}, e, "reason")
            must_fail("unreviewed explanation", a, e, "blind_review", None)
        if t["template"] == "X2":
            must_fail(
                "omit exact threshold",
                {**a, "ids": [k for k in a["ids"] if k != "00971326"]},
                e,
                "answer:ids",
            )
        if t["template"] == "Y4":
            must_fail(
                "batch missing one",
                a,
                [e[0], e[1], ["publish", e[2][1][1:]], e[3]],
                "sequence",
            )
        if t["template"] == "Y2":
            must_fail(
                "wrong namesake",
                a,
                [*e[:2], ["publish", [["00823147", "quantity", 20, 18]]]],
                "sequence",
            )
        if t["template"] == "Y7":
            must_fail(
                "overwrite external change",
                a,
                e + [["publish", [["00823147", "quantity", 21, 18]]]],
                "sequence",
            )
        if t["template"] == "Y9":
            must_fail("reread without reopen", a, [*e[:-1], ["reread"]], "sequence")
        failures.update(label for label, _ in result["rejected"])
        controls.append(
            dict(
                id=n,
                group=t["group"],
                block=t["block"],
                template=t["template"],
                negatives=len(result["rejected"]),
                evidence=digest(proof / (n + ".json")),
            )
        )
    for b in {t["block"] for t in trials}:
        group = [t for t in trials if t["block"] == b]
        assert len(group) == 3 and len({t["assets"]["task.txt"] for t in group}) == 1
        case = read(lab / (b + ".json"))
        src = group[0]["source"]
        base = load(root / src / "logical.jsonl")
        final = apply(base, case["allowed"] + case["external"])
        assert logical(final) == case["digest"] and money(total(final)) == case["final"]
    report = dict(
        stage="offline validation only",
        model_trials=0,
        platform=platform.platform(),
        generation=manifest["generation"],
        packages={p: version(p) for p in ["pandas", "tiktoken", "pywin32"]},
        sqlite=sqlite3.sqlite_version,
        tokenizer="o200k_base",
        sources=datasets,
        positive_controls=len(controls),
        negative_controls=sum(failures.values()),
        rejected=failures,
        additional_checks=probes,
        controls=controls,
        isolation=read(lab / "isolation.json"),
        manifest=digest(lab / "manifest.json"),
        scripts={p.name: digest(p) for p in HERE.glob("*.py")},
    )
    assert set(report["isolation"]) == set(GROUPS)
    for r in report["isolation"].values():
        assert all(
            r[k] == "denied" for k in ["answer", "other", "workbook", "modify_rules"]
        )
        assert r["loopback"] in ("denied", "timeout")
    save(out, report)


if __name__ == "__main__":
    audit(*(Path(x).resolve() for x in sys.argv[1:]))
