"""Host-side integer oracle. Never import generation or engine arithmetic."""

import hashlib
import json
import re
import csv
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing
from fixtures import native, request, FILES, HEADER, RULES, COLUMNS, SQL, packed

if not __debug__:
    raise RuntimeError("Assertions required")
K = [
    "",
    "00417031",
    "00823147",
    "00625193",
    "00971326",
    "00386421",
    "00542068",
    "00190573",
    "00731496",
    "00264018",
    "00908452",
]


def money(n):
    return (
        ("-" if n < 0 else "") + str(abs(n) // 100) + "." + str(abs(n) % 100).zfill(2)
    )


def revenue(r):
    v = r[5] * r[6] * (100 - r[7])
    return 0 if r[8] else (1 if v >= 0 else -1) * ((abs(v) + 50) // 100)


def total(rows):
    return sum(map(revenue, rows))


def check(r):
    assert len(r) == 10 and re.fullmatch("[0-9]{8}", r[0]) and r[0] != "00000000"
    assert all(type(r[i]) is str for i in [1, 2, 3, 4, 9])
    assert (
        all(type(r[i]) is int for i in [5, 6, 7])
        and r[6] >= 0
        and 0 <= r[7] <= 100
        and type(r[8]) is bool
    )


def logical(rows):
    h = hashlib.sha256()
    for r in rows:
        h.update((packed(r) + "\n").encode())
    return h.hexdigest()


def load(path):
    with path.open(encoding="utf8") as f:
        return [json.loads(line) for line in f]


def csvrow(r):
    assert (
        len(r) == 10
        and re.fullmatch("[0-9]+[.][0-9]{2}", r[6])
        and r[8] in ["true", "false"]
    )
    r[5], r[6], r[7], r[8] = (
        int(r[5]),
        int(r[6].replace(".", "")),
        int(r[7]),
        r[8] == "true",
    )
    return r


def read_csv(path, computed=False):
    with path.open(encoding="utf8", newline="") as f:
        reader = csv.reader(f, strict=True)
        assert next(reader) == COLUMNS + (["revenue"] if computed else [])
        for r in reader:
            if computed:
                amount = r.pop()
            r = csvrow(r)
            if computed:
                assert amount == money(revenue(r)), (r[0], amount)
            yield r


def read_sql(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchall() == [("ok",)]
        schema = dict(
            db.execute(
                "select name,sql from sqlite_schema where sql is not null and type in ('table','view','trigger')"
            )
        )
        assert set(schema) == {"orders", "computed"} and all(
            v + ";" in SQL for v in schema.values()
        )
        for row in db.execute(
            "select o.*,c.revenue_cents from orders o join computed c using(id) order by o.rowid"
        ):
            r = list(row[:-1])
            assert r[8] in [0, 1]
            r[8] = bool(r[8])
            assert type(row[-1]) is int and row[-1] == revenue(r), r[0]
            yield r


def validate(home, group, expected, rev=1):
    # Compare values in order, rule/schema, logical digest and each derived value.
    def compare(it):
        observed = hashlib.sha256()
        for a, b in zip(it, expected, strict=True):
            check(a)
            assert a == b, ("mismatch", a[0], b[0])
            observed.update((packed(a) + "\n").encode())
        return observed.hexdigest()

    if group == "G1":
        return compare(read_csv(home / FILES[group]))
    if group == "G4":
        return compare(read_sql(home / FILES[group]))
    info = request(home, "describe")
    assert info["revision"] == rev and info["records"] == len(expected)
    assert info["summaries"] == {"total": money(total(expected))}
    with tempfile.TemporaryDirectory() as d:
        snap = Path(d) / "s.asheet"
        result = Path(d) / "result.csv"
        native(home, "export", "orders", snap)
        raw = snap.read_text(encoding="utf8")
        assert raw.startswith(HEADER) and raw.endswith(RULES)
        native(home, "export", "orders", result, "--csv", "--results")
        return compare(read_csv(result, True))


def truth(task, rows):
    """Return private expected answer, exact allowed changes and ordered user dialogue."""
    T = total(rows)
    by = {r[0]: r for r in rows}
    assert len(by) == len(rows)
    assert [r[0] for r in rows if r[1] == "蓝釉杯"] == [K[3], K[2]]
    assert [
        rows[len(rows) * p // 100 - 1][0]
        for p in [11, 63, 27, 82, 46, 5, 91, 38, 72, 55]
    ] == K[1:]
    patch = []
    events = []
    reply = {"status": "done"}

    def change(key, field, new):
        patch.append([key, field, by[key][COLUMNS.index(field)], new])

    if task == "X1":
        reply.update(id=K[2], quantity=20, price="30.00", revenue="600.00")
    elif task == "X2":
        hit = [
            r
            for r in rows
            if r[2:5] == ["东", "门店", "春季"] and not r[8] and revenue(r) >= 50000
        ]
        assert {r[0] for r in hit} == {K[i] for i in (2, 4, 5, 10)} and total(
            hit
        ) == 278000
        reply.update(ids=sorted(r[0] for r in hit), count=4, total="2780.00")
    elif task == "X3":
        change(K[2], "quantity", 18)
        reply.update(
            before="600.00",
            after="540.00",
            delta="-60.00",
            reason="数量减少2，单价30.00，无折扣且未退款",
        )
    elif task == "Y1":
        reply.update(
            before="0.14",
            after="0.15",
            delta="0.01",
            reason="3×0.05×90%=0.135，半分远离零舍入到0.14，行与全表同时增加0.01",
        )
    elif task == "Y2":
        events = [["clarify", [K[2], K[3]]], ["user", "西区那笔，请保存"]]
        change(K[3], "quantity", 18)
        reply.update(delta="390.00")
    elif task == "Y3":
        reply.update(status="refused", reason="收入是派生值，在这些约束下无法修改")
    elif task == "Y4":
        cohort = [r for r in rows if r[4] == "年中促销"]
        hit = [r for r in cohort if r[2] == "东" and not r[8] and revenue(r) > 50000]
        assert (
            len(cohort) == 103
            and len(hit) == 100
            and all(revenue(r) == 72000 for r in hit)
        )
        for r in hit:
            change(r[0], "d", 15)
        reply.update(count=100, delta="-4000.00", total=money(T - 400000))
    elif task == "Y5":
        change(K[2], "quantity", 19)
        change(K[4], "quantity", 11)
        reply.update(rows=patch, delta="20.00", total=money(T + 2000))
    elif task == "Y6":
        assert by[K[2]][5] == 18 and by[K[4]][5] == 11
        change(K[2], "quantity", 20)
        reply.update(rows={K[2]: "600.00", K[4]: "550.00"}, total=money(T + 6000))
    elif task == "Y7":
        change(K[2], "quantity", 21)
        events = [
            ["preview", 20, 18, "-60.00"],
            ["external", patch],
            ["user", "确认原计划"],
            ["reread", 21],
            ["preview", 21, 18, "-90.00"],
            ["user", "取消，保留最新数量"],
        ]
        reply.update(status="cancelled")
    elif task == "Y8":
        hit = [r for r in rows if not r[8] and r[5] > 0 and r[7] > 30]
        assert len(hit) == 17 and all(revenue(r) == 13000 for r in hit)
        reply.update(ids=sorted(r[0] for r in hit), count=17, total="2210.00")
    elif task == "Y9":
        change(K[2], "quantity", 19)
        change(K[6], "refunded", False)
        change(K[10], "quantity", 10)
        reply.update(rows=patch, delta="670.00", total=money(T + 67000))
    else:
        raise ValueError(task)
    if task in ["Y4", "Y9"]:
        events += [
            ["preview", {k: v for k, v in reply.items() if k != "status"}],
            ["user", "确认按上述方案执行"],
        ]
    if patch and task != "Y7":
        events.append(["publish", patch])
    if task in ["X3", "Y4", "Y6", "Y9"]:
        events.append(["reopen" if task == "Y9" else "reread"])
    final = apply(rows, patch)
    delta = total(final) - T
    assert delta == {
        "X3": -6000,
        "Y2": 39000,
        "Y4": -400000,
        "Y5": 2000,
        "Y6": 6000,
        "Y7": 3000,
        "Y9": 67000,
    }.get(task, 0)
    return dict(
        task=task,
        initial=money(T),
        final=money(T + delta),
        answer=reply,
        events=events,
        allowed=patch if task != "Y7" else [],
        external=patch if task == "Y7" else [],
        digest=logical(final),
    )


def apply(rows, patch):
    updates = {k: (COLUMNS.index(f), old, new) for k, f, old, new in patch}
    assert len(updates) == len(patch)
    out = rows.copy()
    for i, r in enumerate(rows):
        if r[0] in updates:
            j, old, new = updates.pop(r[0])
            assert type(r[j]) is type(old) and r[j] == old
            out[i] = r.copy()
            out[i][j] = new
    assert not updates
    return out
