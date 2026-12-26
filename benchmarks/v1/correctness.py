import tempfile
import sys
import hashlib
import time
from pathlib import Path
from decimal import Decimal
from common import sales, header, table, money, cli, write, sheet, SEED


def fixture(ds, n):
    rows = list(sales(n))
    extra = ""
    rules = ["amount = quantity * price"]
    if ds == 2:
        rules += ["net = ROUND(amount * 0.85,2)"]
    if ds == 3:
        rows = [(k, p, -q if i % 2 else q, c) for i, (k, p, q, c) in enumerate(rows)]
    if ds == 4:
        rules = ["distance = IF(price > 500,price - 500,500 - price)"]
    if ds == 5:
        rules = ["needed = IF(quantity < 80,80 - quantity,0)"]
    if ds == 6:
        rows = [
            (
                k,
                ["甲,乙", '"引号"', "换\n行", "=1+1", "001", "同名", "同名"][i % 7],
                q,
                c,
            )
            for i, (k, p, q, c) in enumerate(rows)
        ]
    if ds == 7:
        extra = "".join(f"v{i}:integer\n" for i in range(96))
    if ds == 8:
        rules += [
            f"step{i} = " + ("amount" if i == 1 else f"step{i - 1}") + " + price"
            for i in range(1, 20)
        ]
    body = table(rows)
    if ds == 7:
        body = "".join(
            line + "," + ",".join(map(str, range(96))) + "\n"
            for line in body.splitlines()
        )
    col = rules[-1].split()[0]
    text = (
        header
        + extra
        + "@data\n"
        + body
        + "@formula\n"
        + "\n".join(rules)
        + f"\n@summary\nresult = SUM({col})\n"
    )
    expected = []
    total = 0
    for k, p, q, c in rows:
        row = dict(id=k, product=p, quantity=str(q), price=money(c))
        value = q * c
        if ds not in (4, 5):
            row["amount"] = money(value)
        if ds == 2:
            value = (value * 85 + 50) // 100
        if ds == 4:
            value = abs(c - 50000)
        if ds == 5:
            value = max(80 - q, 0) * 100
        if ds == 7:
            row.update({f"v{i}": str(i) for i in range(96)})
        if ds == 8:
            for i in range(1, 20):
                row[f"step{i}"] = money((q + i) * c)
            value = (q + 19) * c
        row[col] = str(value // 100) if ds == 5 else money(value)
        expected.append(row)
        total += value
    return text.encode(), expected, Decimal(total) / 100


def judge(v, expected, total):
    assert v["sheet"] == "sales" and len(v["rows"]) == len(expected)
    for actual, want in zip(v["rows"], expected):
        assert actual.keys() == want.keys()
        for k, x in want.items():
            if k in ["id", "product", "quantity", "price"] or k.startswith("v"):
                assert actual[k] == x, (k, actual[k], x)
            else:
                assert Decimal(actual[k]) == Decimal(x), (k, actual[k], x)
    assert Decimal(v["summary"]["result"]) == total


def main(out, home):
    path = home / "sample.asheet"
    records = []
    for ds in range(1, 9):
        for n in (10, 100, 1000):
            data, expected, total = fixture(ds, n)
            path.write_bytes(data)
            v = cli(home, "calculate", path)
            judge(v, expected, total)
            saved = home / "saved.asheet"
            cli(home, "save-as", path, saved)
            judge(cli(home, "calculate", saved), expected, total)
            v["rows"][-1]["product"] = "tamper"
            try:
                judge(v, expected, total)
            except AssertionError:
                pass
            else:
                raise AssertionError("negative control")
            records.append(
                dict(
                    ds=ds,
                    n=n,
                    seed=SEED,
                    sha256=hashlib.sha256(data).hexdigest(),
                    total=str(total),
                    calculate=True,
                    reopen=True,
                    tamperRejected=True,
                )
            )
    write(out / "fixtures.json", records)
    rows = list(sales(100))
    events = []
    for code, source in [
        ("DUPLICATE_KEY", sheet(rows + [rows[0]])),
        (
            "CYCLE",
            sheet(rows).replace(
                "quantity * price", "other + price\nother = revenue + price"
            ),
        ),
    ]:
        path.write_bytes(source.encode())
        cli(home, "validate", path, error=code)
        events.append(code)
    path.write_bytes(sheet(rows).encode())
    cli(home, "import", path, "--book", "demo")

    def req(op, error=None, **kwargs):
        v = cli(home, "request", q=dict(op=op, book="demo", **kwargs), error=error)
        if error:
            events.append(error)
        return v

    def change(i):
        key, _, q, _ = rows[i]
        return dict(key=key, field="quantity", expect=str(q), set=str(q + 1))

    def verify(rev, expected):
        assert req("describe")["revision"] == rev
        dest = home / "export.asheet"
        cli(home, "export", "demo", dest)
        v = cli(home, "calculate", dest)
        assert v["rows"] == [
            dict(id=k, quantity=str(q), price=money(c), product=p, revenue=money(q * c))
            for k, p, q, c in expected
        ]
        assert v["summary"] == dict(
            total_revenue=money(sum(q * c for k, p, q, c in expected))
        )

    req(
        "preview",
        "READ_ONLY",
        baseRevision=1,
        changes=[dict(change(0), field="revenue")],
    )
    req(
        "preview",
        "EXPECT_MISMATCH",
        baseRevision=1,
        changes=[change(0), dict(change(1), expect="999")],
    )
    verify(1, rows)
    p = req("preview", baseRevision=1, changes=[change(0)])
    req("cancel", previewId=p["previewId"])
    req(
        "commit",
        "PREVIEW_EXPIRED",
        baseRevision=1,
        previewId=p["previewId"],
        requestId="cancelled",
    )
    verify(1, rows)
    stale = req("preview", baseRevision=1, changes=[change(1)])
    p = req("preview", baseRevision=1, changes=[change(0)])
    args = dict(baseRevision=1, previewId=p["previewId"], requestId="retry")
    first = req("commit", **args)
    assert req("commit", **args) == first
    events.append("same receipt")
    req(
        "commit",
        "VERSION_CONFLICT",
        baseRevision=1,
        previewId=stale["previewId"],
        requestId="old",
    )
    k, p, q, c = rows[0]
    verify(2, [(k, p, q + 1, c), *rows[1:]])
    undo = req("revert", baseRevision=2, targetRevision=2)
    req("commit", baseRevision=2, previewId=undo["previewId"], requestId="undo")
    verify(3, rows)
    events.append("restored full table")
    write(out / "safety.json", events)
    replay = []
    rows = list(sales(10000))
    path.write_bytes(sheet(rows).encode())
    t = time.perf_counter()
    cli(home, "import", path, "--book", "month")
    init = time.perf_counter() - t
    total = sum(q * c for _, _, q, c in rows)
    for day in range(1, 31):
        idx = day * 137

        def call(op, **kw):
            return cli(home, "request", q=dict(book="month", op=op, **kw))

        start = time.perf_counter()
        before = call("read", key=rows[idx][0], fields=["quantity"])
        assert before["revision"] == day and before["rows"][0]["quantity"] == str(
            rows[idx][2]
        )
        v = call("preview", baseRevision=day, changes=[change(idx)])
        total += rows[idx][3]
        assert v["derived"][-1]["after"] == money(total)
        done = call(
            "commit", baseRevision=day, previewId=v["previewId"], requestId=f"day-{day}"
        )
        after = call("describe")
        ms = (time.perf_counter() - start) * 1000
        assert after["revision"] == day + 1 and after["summaries"][
            "total_revenue"
        ] == money(total)
        assert done["derived"][-1]["after"] == money(total)
        replay.append(
            dict(
                day=day,
                ms=ms,
                revision=day + 1,
                total=money(total),
                db_bytes=(home / "books.sqlite3").stat().st_size,
            )
        )
    dest = home / "month.asheet"
    cli(home, "export", "month", dest)
    for day in range(1, 31):
        k, p, q, c = rows[day * 137]
        rows[day * 137] = (k, p, q + 1, c)
    assert cli(home, "calculate", dest) == cli(home, "calculate", _expected(home, rows))
    write(out / "month.json", dict(init_ms=init * 1000, days=replay, finalAllRows=True))


def _expected(home, rows):
    path = home / "expected.asheet"
    path.write_bytes(sheet(rows).encode())
    return path


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        main(Path(sys.argv[1]), Path(d))
