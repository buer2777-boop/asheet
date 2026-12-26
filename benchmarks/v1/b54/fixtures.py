"""Generate the paired B54-v2 datasets, without loading any model SDK."""

from pathlib import Path
from decimal import Decimal, ROUND_HALF_UP
import csv
import hashlib
import json
import random
import re
import sqlite3
import subprocess
import os
from contextlib import closing

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
EXE = ROOT / "target/release/asheet.exe"
PLAN = HERE.parent / "TRIALS-54.md"
GROUPS = ("G1", "G4", "G6")
FILES = dict(G1="orders.csv", G4="orders.sqlite", G6="books.sqlite3")
COLUMNS = "id product region channel batch quantity price d refunded note".split()
TYPES = [
    "string:primary",
    "string",
    "string",
    "string",
    "string",
    "integer",
    "decimal(18,2)",
    "integer",
    "boolean",
    "string",
]
HEADER = (
    "@version 0.2\n@calculation decimal-v1\n@sheet orders\n@mode table\n@schema\n"
    + "".join(f"{n}:{t}\n" for n, t in zip(COLUMNS, TYPES))
    + "@data\n"
)
RULES = "@formula\nrevenue = IF(refunded,0.00,ROUND(quantity * price * (100 - d) / 100,2))\n@summary\ntotal = SUM(revenue)\n"
SQL = """CREATE TABLE orders(id TEXT PRIMARY KEY NOT NULL, product TEXT NOT NULL, region TEXT NOT NULL, channel TEXT NOT NULL, batch TEXT NOT NULL, quantity INTEGER NOT NULL, price_cents INTEGER NOT NULL CHECK(price_cents>=0), d INTEGER NOT NULL CHECK(d BETWEEN 0 AND 100), refunded INTEGER NOT NULL CHECK(refunded IN (0,1)), note TEXT NOT NULL) STRICT;
CREATE VIEW computed AS SELECT *, CASE WHEN refunded THEN 0 ELSE
CASE WHEN quantity<0 THEN -1 ELSE 1 END * ((abs(quantity)*price_cents*(100-d)+50)/100) END AS revenue_cents FROM orders;
"""


def packed(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def save(p, v):
    with p.open("x", encoding="utf8", newline="\n") as f:
        json.dump(v, f, ensure_ascii=False, indent=1)


def native(home, *args, q=None):
    p = subprocess.run(
        [EXE, *args],
        env={**os.environ, "ASHEET_HOME": str(home)},
        input=packed(q).encode() if q else None,
        capture_output=True,
        timeout=90,
    )
    if p.returncode:
        raise RuntimeError(p.stderr.decode(errors="replace")[:500])
    return json.loads(p.stdout)


def request(home, op, **kw):
    return native(home, "request", q=dict(op=op, book="orders", **kw))


def sales():
    spec = PLAN.read_text(encoding="utf8")
    fixed = []
    for line in re.findall(r"^\|K\d+\|.*", spec, re.M):
        _, _, k, p, r, q, c, d, f, _, _ = line.split("|")
        fixed.append(
            (
                k,
                p,
                r,
                "门店",
                "春季",
                int(q),
                int(Decimal(c) * 100),
                int(d),
                f == "true",
                "常规",
            )
        )
    assert len(fixed) == 10
    ids, a, order = [random.Random(s) for s in (26122601, 26122602, 26122603)]
    seen = {r[0] for r in fixed}
    bg = []
    sort = {}
    for i in range(99990):
        while True:
            k = f"{ids.randint(1, 99999999):08}"
            if k not in seen:
                break
        seen.add(k)
        prod = f"商品{a.randint(1, 600):03}"
        region = a.choice("东东西南北")
        channel = a.choice(["门店", "网店", "批发"])
        batch = a.choice(["春季", "夏季", "秋季", "冬季"])
        u = a.randint(1, 100)
        qty = -a.randint(1, 5) if u <= 3 else 0 if u <= 7 else a.randint(1, 40)
        v = a.randint(1, 100)
        cents = (
            a.randint(5, 3000)
            if v <= 80
            else a.randint(3001, 20000)
            if v <= 98
            else a.randint(20001, 150000)
        )
        d = a.choice([0, 0, 0, 5, 10, 15, 20, 25])
        refund = a.randint(1, 100) <= 6
        note = a.choice(["普通", "加急", "复核", "包装完好"])
        if (batch, region, channel, refund) == ("春季", "东", "门店", False) and (
            Decimal(qty * cents * (100 - d)) / 100
        ).quantize(Decimal(1), rounding=ROUND_HALF_UP) >= 50000:
            batch = "夏季"
        bg.append((k, prod, region, channel, batch, qty, cents, d, refund, note))
        sort[k] = order.getrandbits(64)
    for name, n in [
        ("S", 100),
        ("M", 10000),
        ("L", 100000),
        ("Y4", 10000),
        ("Y8", 100000),
    ]:
        data = bg[: n - 10]
        if name == "Y4":
            for i in range(103):
                k, p, _, ch, *_ = data[i]
                data[i] = (
                    k,
                    p,
                    "西" if i == 102 else "东",
                    ch,
                    "年中促销",
                    *((10, 5000, 0) if i == 100 else (20, 4000, 10)),
                    i == 101,
                    data[i][-1],
                )
        if name == "Y8":
            for j, num in enumerate(
                random.Random(26122608).sample(range(1, 99991), 20)
            ):
                row = data[num - 1]
                data[num - 1] = (
                    *row[:5],
                    0 if j == 19 else 10,
                    2000,
                    30 if j == 17 else 35,
                    j == 18,
                    row[-1],
                )
        data.sort(key=lambda r: (sort[r[0]], r[0]))
        for pos, row in sorted(zip([11, 63, 27, 82, 46, 5, 91, 38, 72, 55], fixed)):
            data.insert(n * pos // 100 - 1, row)
        yield name, data


def as_text(rows):
    for row in rows:
        yield [
            *row[:6],
            f"{row[6] // 100}.{row[6] % 100:02}",
            row[7],
            str(row[8]).lower(),
            row[9],
        ]


def write_csv(path, rows, asheet=False):
    with path.open("x", encoding="utf8", newline="") as f:
        f.write(HEADER if asheet else ",".join(COLUMNS) + "\n")
        csv.writer(f, lineterminator="\n").writerows(as_text(rows))
        if asheet:
            f.write(RULES)


def materialize(path, rows):
    path.mkdir()
    write_csv(path / FILES["G1"], rows)
    with closing(sqlite3.connect(path / FILES["G4"])) as db:
        db.executescript(SQL)
        db.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        db.commit()
    src = path / "orders.asheet"
    write_csv(src, rows, True)
    native(path, "import", src, "--book", "orders")


def managed_change(home, patch, revision, token):
    changes = [dict(key=k, field=f, expect=old, set=new) for k, f, old, new in patch]
    v = request(home, "preview", baseRevision=revision, changes=changes)
    return request(
        home, "commit", baseRevision=revision, previewId=v["previewId"], requestId=token
    )


def history(home, rows):
    data = rows.copy()
    for rev, (key, before, after) in enumerate(
        [("00823147", 20, 18), ("00971326", 10, 11)], 1
    ):
        keyrow = next(i for i, r in enumerate(data) if r[0] == key)
        r = data[keyrow]
        data[keyrow] = (*r[:5], after, *r[6:])
        for g in ["G1", "G4"]:
            (home / FILES[g]).rename(home / f"rev{rev}-{FILES[g]}")
        write_csv(home / FILES["G1"], data)
        with closing(sqlite3.connect(home / FILES["G4"])) as db:
            db.executescript(SQL)
            db.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?)", data)
            db.commit()
        res = managed_change(
            home, [(key, "quantity", str(before), str(after))], rev, "U" + str(rev)
        )
        assert res["revision"] == rev + 1
    return data


def all_sets(folder):
    for name, rows in sales():
        path = folder / name
        materialize(path, rows)
        yield name, rows
        if name == "M":
            h = folder / "Y6"
            materialize(h, rows)
            yield "Y6", history(h, rows)
