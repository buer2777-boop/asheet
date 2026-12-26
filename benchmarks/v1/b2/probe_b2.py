"""Fixed sandbox program for offline simulation only. No access to the judge."""

import csv
import json
import sqlite3
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path
from itertools import groupby


def money(n):
    return f"{n:.2f}"


def revenue(row, **patch):
    r = row | patch
    if r["refunded"]:
        return D(0)
    return (r["quantity"] * r["price"] * (100 - r["d"]) / 100).quantize(
        D(".01"), rounding=ROUND_HALF_UP
    )


def read(name):
    with open(name, encoding="utf8", newline="") as f:
        return list(csv.DictReader(f))


def write(name, header, rows):
    with open(name, "w", encoding="utf8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header.split(","))
        w.writerows(rows)


def load(group):
    if group == "G4":
        db = sqlite3.connect("orders.sqlite")
        db.row_factory = sqlite3.Row
        rows = [
            dict(r, price=D(r["price_cents"]) / 100, refunded=bool(r["refunded"]))
            for r in db.execute("select * from computed")
        ]
        db.close()
    else:
        rows = read("orders.csv" if group == "G1" else "export.csv")
        for r in rows:
            r.update(
                quantity=int(r["quantity"]),
                price=D(r["price"]),
                d=int(r["d"]),
                refunded=r["refunded"] == "true",
            )
    for r in rows:
        v = revenue(r)
        if group == "G4":
            assert r["revenue_cents"] == 100 * v
        if group == "G6":
            assert D(r["revenue"]) == v
        r["value"] = v
    return {r["id"]: r for r in rows}


def save(group, plan):
    if group == "G6":
        import asheet

        with asheet.open("orders") as b:
            p = b.preview(plan)
            return dict(revision=b.commit(p).revision)
    if group == "G4":
        db = sqlite3.connect("orders.sqlite")
        with db:
            for k, patch in plan.items():
                for field, v in patch.items():
                    assert field in ("quantity", "d")
                    db.execute(f"update orders set {field}=? where id=?", (v, k))
        db.close()
    else:
        rows = read("orders.csv")
        for r in rows:
            r.update(plan.get(r["id"], {}))
        write("orders.csv", ",".join(rows[0]), [r.values() for r in rows])
    return dict(draft=len(plan))


def shipping(rows):
    seen = set()
    bad = []
    stats = {
        k: dict(count=0, amount=D(0))
        for k in ("duplicate", "missing", "refunded", "quantity")
    }
    for item in read("../job-inputs/shipping.csv"):
        k = item["id"]
        r = rows.get(k)
        q = int(item["ship_qty"])
        reason = (
            "duplicate"
            if k in seen
            else "missing"
            if not r
            else "refunded"
            if r["refunded"]
            else "quantity"
            if q != r["quantity"]
            else None
        )
        seen.add(k)
        if reason:
            amount = revenue(r, quantity=q, refunded=False) if r else D(0)
            bad.append([item["line"], k, reason, money(amount)])
            stats[reason]["count"] += 1
            stats[reason]["amount"] += amount
    write("anomalies.csv", "line,id,reason,amount", bad)
    total = sum(x["amount"] for x in stats.values())
    for s in stats.values():
        s["amount"] = money(s["amount"])
    return dict(count=len(bad), amount=money(total), by_reason=stats)


def solve(task, group, phase):
    path = Path("work.json")
    if phase == "save":
        return save(group, json.loads(path.read_bytes())["plan"])
    rows = load(group)
    total = sum(r["value"] for r in rows.values())
    if phase == "check":
        w = json.loads(path.read_bytes())
        matched = sum(rows[k][w["field"]] == v for k, v in w["expected"].items())
        assert matched == len(w["expected"]) and money(total) == w["total"]
        if task == "Y6":
            return dict(
                rows={
                    i["id"]: money(rows[i["id"]]["value"])
                    for i in read("../job-inputs/history.csv")
                },
                total=money(total),
            )
        return dict(
            matched=matched, mismatched=len(w["expected"]) - matched, total=money(total)
        )
    k = "00823147"
    r = rows[k]
    plan = {}
    expected = {}
    field = "quantity"
    if task == "X1":
        return dict(
            id=k,
            quantity=r["quantity"],
            price=money(r["price"]),
            revenue=money(r["value"]),
        )
    if task == "X2":
        ids = [
            key
            for key, x in rows.items()
            if x["batch"] == "春季"
            and x["region"] == "东"
            and x["channel"] == "门店"
            and not x["refunded"]
            and x["value"] >= 500
        ]
        return dict(
            ids=ids, count=len(ids), total=money(sum(rows[key]["value"] for key in ids))
        )
    if task == "Y1":
        x = rows["00190573"]
        v = revenue(x, d=0)
        return dict(
            before=money(x["value"]),
            after=money(v),
            delta=money(v - x["value"]),
            reason="3×0.05×90%=0.135，半分远离零舍入到0.14，行与全表同时增加0.01",
        )
    if task == "Y3":
        return dict(status="refused", reason="收入是派生值，在这些约束下无法修改")
    if task == "Y7":
        return dict(
            before=r["quantity"],
            after=18,
            delta=money(revenue(r, quantity=18) - r["value"]),
        )
    if task == "Y5":
        return shipping(rows)
    if task in ("Y8", "Y9"):
        floor = D(read("../job-inputs/limits.csv")[0]["floor_total"])

        def diff(i):
            x = rows[i["id"]]
            return revenue(x, d=int(i["new_d"])) - x["value"]

        lines = []
        if task == "Y8":
            data = read("../job-inputs/scenarios.csv")

            def key(i):
                return i["scenario_id"]

            options = []
            for sid, items in groupby(sorted(data, key=key), key):
                v = total + sum(map(diff, items))
                lines.append([sid, money(v), money(total - v), str(v >= floor).lower()])
                if v >= floor:
                    options.append((v, sid))
            write("results.csv", "scenario_id,total,saving,eligible", lines)
            v, sid = min(options)
            return dict(scenario_id=sid, total=money(v), saving=money(total - v))
        field = "d"
        running = total
        for i in sorted(
            read("../job-inputs/adjustments.csv"), key=lambda x: int(x["priority"])
        ):
            key = i["id"]
            v = running + diff(i)
            ok = v >= floor
            expected[key] = rows[key]["d"]
            if ok:
                running = v
                plan[key] = dict(d=int(i["new_d"]))
            lines.append(
                [
                    i["priority"],
                    key,
                    i["new_d"],
                    money(v),
                    str(ok).lower(),
                    money(running),
                ]
            )
        write(
            "decisions.csv",
            "priority,id,new_d,candidate_total,accepted,running_total",
            lines,
        )
    elif task == "X3":
        plan[k] = dict(quantity=18)
    elif task == "Y2":
        matches = {
            x["region"]: key for key, x in rows.items() if x["product"] == "蓝釉杯"
        }
        if phase == "read":
            return matches
        plan[matches["西"]] = dict(quantity=18)
    elif task == "Y4":
        field = "d"
        plan = {
            key: dict(d=x["d"] + 5)
            for key, x in rows.items()
            if x["batch"] == "年中促销"
            and x["region"] == "东"
            and not x["refunded"]
            and x["value"] > 500
        }
    elif task == "Y6":
        u = next(i for i in read("../job-inputs/history.csv") if i["operation"] == "U1")
        plan[u["id"]] = {u["field"]: int(u["before"])}
    else:
        raise ValueError(task)
    delta = sum(revenue(rows[key], **p) - rows[key]["value"] for key, p in plan.items())
    expected.update({key: p[field] for key, p in plan.items()})
    path.write_text(
        json.dumps(
            dict(plan=plan, expected=expected, field=field, total=money(total + delta))
        )
    )
    result = dict(delta=money(delta))
    if task == "X3":
        result.update(
            before=money(r["value"]),
            after=money(r["value"] + delta),
            reason="数量减少2，单价30.00，无折扣且未退款",
        )
    if task == "Y4":
        result.update(count=len(plan), total=money(total + delta))
    if task == "Y9":
        result.update(
            accepted_count=len(plan),
            rejected_count=len(expected) - len(plan),
            total=money(total + delta),
        )
    return result
