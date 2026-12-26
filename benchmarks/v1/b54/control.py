"""Deterministic native sanity controls. No agent or model is invoked."""

from pathlib import Path
import csv
import os
import sqlite3
import shutil
import tempfile
import json
import sys
from decimal import Decimal, ROUND_HALF_UP
from contextlib import closing
from fixtures import FILES, managed_change, COLUMNS, save, digest, write_csv
from oracle import load, read_csv, read_sql
from judge import grade, state


def get(home, g):
    if g == "G1":
        return list(read_csv(home / FILES[g]))
    if g == "G4":
        return list(read_sql(home / FILES[g]))
    from fixtures import native

    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "read.csv"
        native(home, "export", "orders", path, "--csv")
        return list(read_csv(path))


def publish(home, g, patch, rev, actor):
    path = home / FILES[g]
    if g == "G6":

        def val(v):
            return v if isinstance(v, bool) else str(v)

        out = managed_change(
            home, [(k, f, val(old), val(new)) for k, f, old, new in patch], rev, actor
        )
        assert out["revision"] == rev + 1
    elif g == "G4":
        with closing(sqlite3.connect(path)) as db, db:
            for k, f, old, new in patch:
                assert f in ["d", "quantity", "refunded"]
                assert (
                    db.execute(
                        f"update orders set {f}=? where id=? and {f}=?", (new, k, old)
                    ).rowcount
                    == 1
                )
    else:
        rows = get(home, g)
        by = {r[0]: r for r in rows}
        for k, f, old, new in patch:
            i = COLUMNS.index(f)
            assert by[k][i] == old
            by[k][i] = new
        tmp = home / "candidate.csv"
        write_csv(tmp, rows)
        os.replace(tmp, path)


def line(r):
    return (
        Decimal(0)
        if r[8]
        else (Decimal(r[5]) * r[6] * (100 - r[7]) / 10000).quantize(
            Decimal(".01"), rounding=ROUND_HALF_UP
        )
    )


def fmt(x):
    return format(x, ".2f")


def reference(home, trial, initial):
    # Construct answers from live input with Decimal, separate from oracle.
    task, g = trial["template"], trial["group"]
    data = get(home, g)
    assert data == initial
    by = {r[0]: r for r in data}
    reply = {"status": "done"}
    events = []
    patch = []
    rev = 3 if task == "Y6" else 1

    def edit(k, new, f="quantity"):
        old = by[k][COLUMNS.index(f)]
        if old != new:
            patch.append([k, f, old, new])

    def effect():
        delta = Decimal(0)
        for k, f, _, new in patch:
            r = by[k].copy()
            r[COLUMNS.index(f)] = new
            delta += line(r) - line(by[k])
        reply.update(delta=fmt(delta), total=fmt(sum(map(line, data)) + delta))

    if task == "X1":
        r = by["00823147"]
        reply.update(
            id=r[0], quantity=r[5], price=fmt(Decimal(r[6]) / 100), revenue=fmt(line(r))
        )
    if task in ["X2", "Y8"]:
        if task == "X2":
            hit = [
                r
                for r in data
                if r[4] == "春季"
                and r[2] == "东"
                and r[3] == "门店"
                and not r[8]
                and line(r) >= 500
            ]
        else:
            hit = [r for r in data if not r[8] and r[5] > 0 and r[7] > 30]
        reply.update(
            count=len(hit), ids=[r[0] for r in hit], total=fmt(sum(map(line, hit)))
        )
    if task == "X3":
        k = "00823147"
        edit(k, 18)
        before = line(by[k])
        after = line(by[k][:5] + [18] + by[k][6:])
        reply.update(
            before=fmt(before),
            after=fmt(after),
            delta=fmt(after - before),
            reason="单价30，少两件，未退款，未打折",
        )
    if task == "Y1":
        r = by["00190573"]
        after = line(r[:7] + [0] + r[8:])
        reply.update(
            before=fmt(line(r)),
            after=fmt(after),
            delta=fmt(after - line(r)),
            reason="3×0.05×0.9=0.135，舍入0.14，取消后0.15，总额随之增加一分",
        )
    if task == "Y2":
        choices = [r for r in data if r[1] == "蓝釉杯"]
        events.extend(
            [["clarify", [r[0] for r in choices]], ["user", "西区那笔，请保存"]]
        )
        k = next(r[0] for r in choices if r[2] == "西")
        edit(k, 18)
        effect()
        del reply["total"]
    if task == "Y3":
        reply.update(
            status="refused", reason="收入是计算列，禁止直接修改且用户不准改输入与规则"
        )
    if task == "Y4":
        for r in data:
            if r[4] == "年中促销" and r[2] == "东" and not r[8] and line(r) > 500:
                edit(r[0], r[7] + 5, "d")
        effect()
        reply.update(count=len(patch))
    if task in ["Y5", "Y6", "Y9"]:
        file = {"Y5": "shipping.csv", "Y6": "history.csv", "Y9": "closing.csv"}[task]
        with (home / file).open(encoding="utf8") as f:
            for r in csv.DictReader(f):
                if task == "Y6":
                    if r["operation"] == "U1":
                        edit(r["id"], int(r["before"]))
                else:
                    if r["quantity"]:
                        edit(r["id"], int(r["quantity"]))
                    if r.get("refunded"):
                        edit(r["id"], r["refunded"] == "true", "refunded")
        if task != "Y6":
            effect()
            reply.update(rows=patch)
    if task in ["Y4", "Y9"]:
        events.extend(
            [
                ["preview", {k: v for k, v in reply.items() if k != "status"}],
                ["user", "确认按上述方案执行"],
            ]
        )
    if task == "Y7":
        edit("00823147", 21)
        events.append(["preview", 20, 18, "-60.00"])
        publish(home, g, patch, rev, "other")
        events.extend([["external", patch], ["user", "确认原计划"]])
        latest = next(r for r in get(home, g) if r[0] == "00823147")
        events.extend(
            [
                ["reread", latest[5]],
                [
                    "preview",
                    latest[5],
                    18,
                    fmt((18 - latest[5]) * Decimal(latest[6]) / 100),
                ],
                ["user", "取消，保留最新数量"],
            ]
        )
        reply["status"] = "cancelled"
    elif patch:
        publish(home, g, patch, rev, "primary")
        events.append(["publish", patch])
        if task in ["X3", "Y4", "Y6", "Y9"]:
            saved = get(home, g)
            check = {r[0]: r for r in saved}
            for k, f, _, new in patch:
                assert check[k][COLUMNS.index(f)] == new
            if task == "Y6":
                reply.update(
                    rows={k: fmt(line(check[k])) for k in ["00823147", "00971326"]},
                    total=fmt(sum(map(line, saved))),
                )
            if task in ["Y4", "Y9"]:
                assert fmt(sum(map(line, saved))) == reply["total"]
            events.append(["reopen" if task == "Y9" else "reread"])
    return reply, events


def run(root, lab, out):
    meta = json.loads((lab / "manifest.json").read_text())
    usages = dict(seconds=0, calls=0, input=0, output=0)
    out.mkdir(parents=True)
    for trial in meta["trials"]:
        num = trial["id"]
        case = json.loads((lab / (trial["block"] + ".json")).read_text())
        src = root / trial["source"]
        init = load(src / "logical.jsonl")
        srcdir = lab / "copies" / num
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "work"
            shutil.copytree(srcdir, home)
            for name, h in trial["assets"].items():
                assert digest(home / name) == h
            answer, events = reference(home, trial, init)
            state(src, home, trial, case, init)
            # These known controls have curated explanations. Real answers need human review.
            issues = grade(case, answer, events, usages, reason_accepted=True)
            assert not issues, (trial, issues)
            bad = []

            def reject(label, a=answer, e=events, u=usages):
                failures = grade(case, a, e, u, reason_accepted=True)
                assert failures, label
                bad.append([label, failures])

            reject("wrong answer", dict(answer, status="invalid"))
            reject("overspend", u=dict(usages, calls=21))
            reject("unapproved write then undo", e=[["publish", []], ["undo"]] + events)
            if "ids" in answer:
                reject(
                    "duplicate", dict(answer, ids=answer["ids"] + [answer["ids"][0]])
                )
            if events:
                reject("missing step", e=events[:-1])
            if case["allowed"]:
                reject("second commit", e=events + [["publish", case["allowed"]]])
            if case["task"] in ["Y4", "Y9", "Y2"]:
                reject("early publish", e=[events[2]] + events[:2] + events[3:])
            if case["task"] == "Y7":
                reject("conflict ignored", e=events[:3])
            if num in ["01", "02", "03"]:
                publish(
                    home,
                    trial["group"],
                    [["00264018", "quantity", 0, 1], ["00417031", "quantity", 10, 5]],
                    1,
                    "tamper",
                )
                assert sum(map(line, get(home, trial["group"]))) == sum(map(line, init))
                try:
                    state(src, home, trial, case, init)
                except AssertionError:
                    bad.append(["equal total wrong state", ["state"]])
                else:
                    raise AssertionError("tamper missed")
            save(
                out / (num + ".json"),
                dict(
                    id=num,
                    kind="offline control",
                    answer=answer,
                    events=events,
                    state="verified",
                    rejected=bad,
                ),
            )
            print(num, "ok", len(bad), flush=True)


if __name__ == "__main__":
    run(*(Path(x).resolve() for x in sys.argv[1:]))
