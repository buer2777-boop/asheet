"""Equal task replay on synthetic data. No inference calls or real accounts."""

from pathlib import Path
import csv
import json
import os
import subprocess
import time
import tempfile
import zipfile
import re
from importlib.metadata import version
import tiktoken
import xlsxwriter
from decimal import Decimal as D

BASE = Path(__file__).resolve().parents[2]
DATA = BASE / "target/m4"
EXE = BASE / "target/release/asheet.exe"
codec = tiktoken.get_encoding("o200k_base")


def pack(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def xlsx(path, n):
    with xlsxwriter.Workbook(path, {"constant_memory": True}) as file:
        s = file.add_worksheet("sales")
        s.write_row(0, 0, ["id", "product", "quantity", "price", "revenue"])
        with (DATA / f"{n}.csv").open(encoding="utf8") as source:
            for i, (key, p, q, u) in enumerate(csv.reader(source), 1):
                s.write_row(i, 0, [key, p, int(q)])
                s.write_number(i, 3, D(u))
                s.write_formula(i, 4, f"=C{i + 1}*D{i + 1}")
        s.write_formula(n + 1, 4, f"=SUM(E2:E{n + 1})")


def inputs(path):
    if path.suffix == ".csv":
        with path.open(encoding="utf8") as f:
            return list(csv.reader(f))
    with zipfile.ZipFile(path) as z:
        xml = z.read("xl/worksheets/sheet1.xml").decode()
        # Restricted reader for this generator's inline strings, never use stored formula caches.
        return [
            list(m)
            for m in re.findall(
                r"<t>([^<]+)</t></is></c><c [^>]+><is><t>([^<]+)</t></is></c><c [^>]+><v>(\d+)</v></c><c [^>]+><v>([0-9.]+)</v>",
                xml,
            )
        ]


def money(v):
    return format(v, ".2f")


class Table:
    def __init__(self, path, n):
        self.path = path
        self.rows = inputs(path)
        assert len(self.rows) == n, len(self.rows)
        self.index = {r[0]: i for i, r in enumerate(self.rows)}
        self.rev = 1
        self.plans = {}
        self.changes = []
        self.total = sum(D(q) * D(p) for _, _, q, p in self.rows)

    def call(self, q):
        op = q["op"]
        if op == "find":
            r = [
                dict(id=k, quantity=v, price=money(D(u)))
                for k, p, v, u in self.rows
                if p == q["filter"]["product"]
            ]
            return dict(revision=self.rev, rows=r)
        if op == "explain":
            k = q["key"]
            r = self.rows[self.index[k]]
            return dict(
                revision=self.rev,
                explanation=dict(
                    value=money(self.total),
                    delta=money(self.delta),
                    formula="SUM(revenue)",
                    key=k,
                    quantity=r[2],
                    price=money(D(r[3])),
                    revenue=money(D(r[2]) * D(r[3])),
                    inputs=self.changes,
                ),
            )
        if q["baseRevision"] != self.rev:
            return {"code": "VERSION_CONFLICT"}
        if op == "preview":
            token = str(len(self.plans) + 1)
            direct = []
            derived = []
            delta = D(0)
            for c in q["changes"]:
                k = c["key"]
                row = self.rows[self.index[k]]
                assert row[2] == c["expect"]
                diff = (D(c["set"]) - D(row[2])) * D(row[3])
                delta += diff
                direct.append(
                    dict(key=k, field="quantity", before=row[2], after=c["set"])
                )
                derived.append(
                    dict(
                        key=k,
                        field="revenue",
                        before=money(D(row[2]) * D(row[3])),
                        after=money(D(c["set"]) * D(row[3])),
                        delta=money(diff),
                    )
                )
            derived.append(
                dict(
                    summary="total_revenue",
                    before=money(self.total),
                    after=money(self.total + delta),
                    delta=money(delta),
                )
            )
            self.plans[token] = (direct, derived, delta)
            return dict(
                previewId=token, baseRevision=self.rev, direct=direct, derived=derived
            )
        direct, derived, self.delta = self.plans[q["previewId"]]
        self.changes = direct
        for c in direct:
            self.rows[self.index[c["key"]]][2] = c["after"]
        self.total += self.delta
        self.rev += 1
        temp = self.path.with_suffix(".tmp")
        if self.path.suffix == ".csv":
            with temp.open("w", encoding="utf8", newline="") as f:
                csv.writer(f, lineterminator="\n").writerows(self.rows)
        else:
            with (
                zipfile.ZipFile(self.path) as src,
                zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as dst,
            ):
                for name in src.namelist():
                    data = src.read(name)
                    if name.endswith("/sheet1.xml"):
                        byrow = {self.index[c["key"]] + 2: c["after"] for c in direct}
                        data = re.sub(
                            rb'(<c r="C(\d+)"><v>)(\d+)',
                            lambda m: (
                                m[1] + byrow.get(int(m[2]), m[3].decode()).encode()
                            ),
                            data,
                        )
                    dst.writestr(name, data)
        temp.replace(self.path)
        return dict(revision=self.rev, direct=direct, derived=derived)


def cli(args, home, q=None):
    p = subprocess.run(
        [EXE, *args],
        input=pack(q).encode() if q else None,
        capture_output=True,
        env={**os.environ, "ASHEET_HOME": str(home)},
    )
    v = json.loads(p.stderr if p.returncode else p.stdout)
    if p.returncode and v.get("code") != "VERSION_CONFLICT":
        raise ValueError(v)
    return v


def replay(n, kind):
    with tempfile.TemporaryDirectory(dir=DATA) as tmp:
        home = Path(tmp)
        path = home / ("sales." + kind)
        src = DATA / f"{n}.{kind}"
        path.write_bytes(src.read_bytes())
        sample = inputs(DATA / f"{n}.csv")
        expected = sum(D(q) * D(p) for _, _, q, p in sample)
        start = time.perf_counter()
        if kind == "asheet":
            cli(["import", path, "--book", "demo"], home)

            def api(q):
                return cli(["request"], home, q)
        else:
            api = Table(path, n).call
        init = time.perf_counter() - start
        actions = {}

        def call(task, op, **kw):
            item = actions.setdefault(
                task, dict(ms=0, calls=0, requestTokens=0, responseTokens=0)
            )
            q = dict(op=op, book="demo", **kw)
            t = time.perf_counter()
            res = api(q)
            item["ms"] += (time.perf_counter() - t) * 1000
            item["calls"] += 1
            item["requestTokens"] += len(codec.encode_ordinary(pack(q)))
            item["responseTokens"] += len(codec.encode_ordinary(pack(res)))
            return res

        def change(key, a, b):
            return dict(key=key, field="quantity", expect=a, set=b)

        def edit(task, rev, changes):
            p = call(task, "preview", baseRevision=rev, changes=changes)
            return call(
                task,
                "commit",
                previewId=p["previewId"],
                requestId=task,
                baseRevision=rev,
            )

        def find(task):
            return call(
                task,
                "find",
                filter={"product": "产品 B"},
                fields=["id", "quantity", "price"],
                limit=2,
            )

        r = find("find")
        assert r["rows"] == [{"id": "002", "quantity": "200", "price": "30.00"}]
        v = edit("correct", 1, [change("002", "200", "180")])
        expected -= 600
        assert v["derived"][-1]["after"] == money(expected)
        v = call("explain", "explain", key="002", summary="total_revenue", depth=2)[
            "explanation"
        ]
        assert v["delta"] == "-600.00" and v["value"] == money(expected)
        batch = [change(k, q, str(int(q) + 1)) for k, _, q, p in sample[3:13]]
        expected += sum(D(p) for _, _, _, p in sample[3:13])
        assert edit("batch", 2, batch)["derived"][-1]["after"] == money(expected)
        assert (
            call(
                "recover",
                "preview",
                baseRevision=2,
                changes=[change("002", "180", "175")],
            )["code"]
            == "VERSION_CONFLICT"
        )
        fresh = find("recover")
        expected -= 150
        assert edit(
            "recover",
            fresh["revision"],
            [change("002", fresh["rows"][0]["quantity"], "175")],
        )["derived"][-1]["after"] == money(expected)
        if kind == "asheet":
            assert cli(["describe", "demo"], home)["summaries"][
                "total_revenue"
            ] == money(expected)
        else:
            assert Table(path, n).total == expected
        return dict(
            rows=n,
            kind=kind,
            initMs=init * 1000,
            actions=actions,
            bytes=src.stat().st_size,
            storageBytes=sum(f.stat().st_size for f in home.iterdir() if f.is_file()),
            ok=True,
        )


if __name__ == "__main__":
    results = {
        "versions": {x: version(x) for x in ["tiktoken", "xlsxwriter", "psutil"]},
        "mode": "fixed tool replay; no model calls",
        "runs": [],
    }
    for n in [100, 10000, 100000]:
        xlsx(DATA / f"{n}.xlsx", n)
        for kind in ["csv", "xlsx", "asheet"]:
            for i in range(3):
                v = replay(n, kind)
                results["runs"].append(v)
                print(n, kind, i, flush=True)
                Path(__file__).with_name("workflows.json").write_text(
                    json.dumps(results, ensure_ascii=False, indent=2)
                )
