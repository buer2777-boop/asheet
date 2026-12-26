from common import cli, table, sheet, header, rules, money, SEED, sales, dump, write
import csv
import json
import sqlite3
import random
import sys
import time
import tempfile
import zlib
from pathlib import Path
from decimal import Decimal
from statistics import median
import tiktoken
import openpyxl
import pandas as pd
import duckdb

columns = ["id", "product", "quantity", "price"]
schema = header + rules
codec = tiktoken.get_encoding("o200k_base")


def size(name, n, parts, text=True):
    return dict(
        kind=name,
        n=n,
        bytes=sum(map(len, parts)),
        compressed=sum(len(zlib.compress(b, 9)) for b in parts),
        tokens=sum(len(codec.encode_ordinary(b.decode())) for b in parts)
        if text
        else None,
    )


def run(n, home):
    rows = list(sales(n))
    raw = [(k, p, q, money(c)) for k, p, q, c in rows]
    expected = sum(q * c for _, _, q, c in rows)
    report = []
    file = home / "sales.asheet"
    file.write_bytes(sheet(rows).encode())
    report.append(size("asheet", n, [file.read_bytes()]))
    answer = cli(home, "calculate", file)
    assert answer["summary"]["total_revenue"] == money(expected)
    assert [
        (v["id"], v["product"], int(v["quantity"]), v["price"]) for v in answer["rows"]
    ] == raw
    data = home / "sales.csv"
    data.write_bytes((",".join(columns) + "\n" + table(rows)).encode())
    report.append(size("csv", n, [data.read_bytes(), schema.encode()]))
    for name, payload in [
        ("objects", [dict(zip(columns, r)) for r in raw]),
        ("compact", raw),
        (
            "cells",
            [
                [[f"{col}{i}", v] for col, v in zip("ABCDE", (*r, f"=C{i}*D{i}"))]
                for i, r in enumerate(raw, 2)
            ],
        ),
    ]:
        b = dump(dict(schema=schema, rows=payload)).encode()
        report.append(size(name, n, [b]))
        restored = json.loads(b)["rows"]
        if name == "objects":
            restored = [[v[k] for k in columns] for v in restored]
        if name == "cells":
            restored = [[cell[1] for cell in row[:4]] for row in restored]
        assert list(map(tuple, restored)) == raw
    xfile = home / "sales.xlsx"
    book = openpyxl.Workbook(write_only=True)
    ws = book.create_sheet("sales")
    ws.append(columns)
    for r in raw:
        ws.append(r)
    book.create_sheet("schema").append([schema])
    book.save(xfile)
    report.append(size("xlsx", n, [xfile.read_bytes()], False))
    db = home / "sales.sqlite"
    con = sqlite3.connect(db)
    con.execute(
        "create table sales(id text primary key,product text,quantity integer,cents integer)"
    )
    con.executemany("insert into sales values(?,?,?,?)", rows)
    con.execute("create view computed as select *,quantity*cents as revenue from sales")
    con.execute("create table meta(schema text)")
    con.execute("insert into meta values(?)", (schema,))
    con.commit()
    con.close()
    report.append(size("sqlite", n, [db.read_bytes()], False))
    # E03. Time from already imported modules and existing files. Validate
    # the entire input outside lookup timings, with no updates in this run.
    indices = random.Random(SEED).choices(range(n), k=1000)
    groups = ["csv", "pandas", "xlsx", "sqlite", "duckdb", "cli"]
    random.Random(SEED + n).shuffle(groups)
    traces = []
    for kind in groups:
        start = time.perf_counter_ns()
        if kind == "csv":
            with data.open(encoding="utf8") as f:
                it = csv.reader(f)
                next(it)
                lookup = {k: (p, int(q), Decimal(price)) for k, p, q, price in it}
        elif kind == "xlsx":
            book = openpyxl.load_workbook(xfile, read_only=True)
            lookup = {
                k: (p, q, Decimal(price))
                for k, p, q, price in book["sales"].iter_rows(
                    min_row=2, values_only=True
                )
            }
            book.close()
        elif kind == "pandas":
            df = pd.read_csv(data, dtype={"id": str, "price": str})
            df["cents"] = (
                df.pop("price").str.replace(".", "", regex=False).astype("int64")
            )
            df["revenue"] = df.quantity * df.cents
            df = df.set_index("id", verify_integrity=True)
        elif kind == "sqlite":
            con = sqlite3.connect(db)
        elif kind == "duckdb":
            con = duckdb.connect()
            con.execute(
                "create table sales as select id, product, quantity, cast(cast(price as decimal(18,2))*100 as bigint) as cents from read_csv(?,columns={'id':'VARCHAR','product':'VARCHAR','quantity':'INTEGER','price':'VARCHAR'})",
                [str(data)],
            )
            con.execute("create unique index pk on sales(id)")
        init = time.perf_counter_ns() - start
        times = []
        for idx in indices:
            k, _, q, c = rows[idx]
            t = time.perf_counter_ns()
            if kind == "cli":
                value = cli(
                    home, "request", file, q=dict(op="read", key=k, fields=["revenue"])
                )["rows"][0]["revenue"]
            elif kind in ["csv", "xlsx"]:
                _, qty, price = lookup[k]
                value = str(qty * price)
            elif kind == "pandas":
                value = money(int(df.at[k, "revenue"]))
            else:
                value = money(
                    con.execute(
                        "select quantity*cents from sales where id=?", [k]
                    ).fetchone()[0]
                )
            times.append(time.perf_counter_ns() - t)
            assert value == money(q * c)
        if kind in ["sqlite", "duckdb"]:
            assert con.execute("select * from sales order by id").fetchall() == rows
            con.close()
        elif kind == "pandas":
            assert (
                list(df[["product", "quantity", "cents"]].itertuples(name=None)) == rows
            )
        elif kind in ["csv", "xlsx"]:
            assert [
                (k, p, q, int(price * 100)) for k, (p, q, price) in lookup.items()
            ] == rows
        traces.append(
            dict(
                n=n,
                group=kind,
                init_ns=init,
                median_us=median(times) / 1000,
                ns=times,
                cumulative_ms={
                    str(i): (init + sum(times[:i])) / 1e6 for i in (1, 10, 100, 1000)
                },
            )
        )
    return report, traces


if __name__ == "__main__":
    out = Path(sys.argv[1])
    for n in (100, 10000, 100000):
        with tempfile.TemporaryDirectory() as d:
            a, e = run(n, Path(d))
            write(out / f"formats-{n}.json", a)
            write(out / f"reuse-{n}.json", e)
