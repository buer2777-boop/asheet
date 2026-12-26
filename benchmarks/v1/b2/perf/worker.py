"""One fresh process per isolated workload. Timings never include the observer."""

import json
import os
import sys
from time import perf_counter_ns as clock

KEY = "00823147"
FIELDS = ["d", "revenue"]
FILTER = dict(batch="春季", region="东", channel="门店", refunded=False)


def cents(value):
    return int(str(value).replace(".", ""))


def revenue(row, d):
    if row[8] == "true":
        return 0
    a = int(row[5]) * cents(row[6]) * (100 - d)
    return (abs(a) + 50) // 100 * (-1 if a < 0 else 1)


class CSV:
    def __init__(self):
        import csv

        self.csv = csv
        with open("orders.csv", encoding="utf8", newline="") as f:
            reader = csv.reader(f)
            self.header = next(reader)
            self.rows = {r[0]: r for r in reader}
        self.total = sum(revenue(r, int(r[7])) for r in self.rows.values())
        self.rev = 1

    def read(self, key):
        row = self.rows[key]
        d = int(row[7])
        return [key, d, revenue(row, d)]

    def batch(self, keys):
        return [self.read(k) for k in keys]

    def find(self):
        return [
            [r[0], v]
            for r in self.rows.values()
            if r[2:5] == ["东", "门店", "春季"]
            and r[8] == "false"
            and (v := revenue(r, int(r[7]))) >= 50000
        ]

    def trial(self, changes, commit):
        total = self.total
        for k, d in changes:
            row = self.rows[k]
            total += revenue(row, d) - revenue(row, int(row[7]))
        if commit:
            for k, d in changes:
                self.rows[k][7] = str(d)
            with open("new.csv", "x", encoding="utf8", newline="") as f:
                writer = self.csv.writer(f, lineterminator="\n")
                writer.writerow(self.header)
                writer.writerows(self.rows.values())
                f.flush()
                os.fsync(f.fileno())
            os.replace("new.csv", "orders.csv")
            self.total = total
            self.rev += 1
        return total

    def observe(self, key):
        with open("orders.csv", encoding="utf8", newline="") as f:
            r = next(r for r in self.csv.reader(f) if r[0] == key)
        return [key, int(r[7]), revenue(r, int(r[7]))]

    def close(self):
        pass


class SQL:
    select = "SELECT id,d,revenue_cents FROM computed WHERE id=?"

    def __init__(self):
        import sqlite3

        self.sqlite = sqlite3
        self.db = sqlite3.connect("orders.sqlite")
        self.db.execute("PRAGMA synchronous=FULL")
        self.total = self.db.execute(
            "SELECT SUM(revenue_cents) FROM computed"
        ).fetchone()[0]
        self.rev = 1

    def read(self, key):
        return list(self.db.execute(self.select, (key,)).fetchone())

    def batch(self, keys):
        rows = {
            r[0]: list(r)
            for r in self.db.execute(
                "SELECT id,d,revenue_cents FROM computed WHERE id IN ("
                + ",".join("?" for _ in keys)
                + ")",
                keys,
            )
        }
        return [rows[k] for k in keys]

    def find(self):
        return [
            list(r)
            for r in self.db.execute(
                "SELECT id,revenue_cents FROM computed WHERE batch='春季' AND region='东' AND channel='门店' AND refunded=0 AND revenue_cents>=50000"
            )
        ]

    def trial(self, changes, commit):
        total = self.total
        for k, d in changes:
            q, p, refund, old = self.db.execute(
                "SELECT quantity,price_cents,refunded,revenue_cents FROM computed WHERE id=?",
                (k,),
            ).fetchone()
            raw = q * p * (100 - d)
            total += (
                0 if refund else (abs(raw) + 50) // 100 * (-1 if raw < 0 else 1)
            ) - old
        if commit:
            with self.db:
                cur = self.db.executemany(
                    "UPDATE orders SET d=? WHERE id=?", [(d, k) for k, d in changes]
                )
                assert cur.rowcount == len(changes)
            self.total = total
            self.rev += 1
        return total

    def observe(self, key):
        db = self.sqlite.connect("orders.sqlite")
        try:
            return list(db.execute(self.select, (key,)).fetchone())
        finally:
            db.close()

    def close(self):
        self.db.close()


class Managed:
    def __init__(self, path):
        import asheet
        import subprocess
        from asheet._session import LocalSession

        self.requests = 0
        self.run = subprocess.check_output
        self.exe = os.environ["ASHEET_CLI"]
        outer = self

        class Measured(LocalSession):
            def _send(self, wire):
                outer.requests += 1
                if path == "cli":
                    raw = outer.run([outer.exe, "request"], input=wire, timeout=90)
                    return b'{"ok":true,"result":' + raw.strip() + b"}\n"
                return super()._send(wire)

        self.b = asheet.Book("orders", Measured())
        self.rev = 1

    @staticmethod
    def row(r):
        return [r["id"], int(r["d"]), cents(r["revenue"])]

    def read(self, key):
        return self.row(self.b.get(key, FIELDS))

    def batch(self, keys):
        return [self.row(r) for r in self.b.get_many(keys, FIELDS)]

    def find(self):
        return [
            [r["id"], v]
            for r in self.b.find(fields=["revenue"], where=FILTER)
            if (v := cents(r["revenue"])) >= 50000
        ]

    def trial(self, changes, commit):
        p = self.b.preview({k: {"d": d} for k, d in changes})
        assert p.count == p.changed_cells == len(changes)
        total = cents(p.total)
        if commit:
            r = self.b.commit(p, request_id=f"write-{self.rev}")
            assert r.committed and r.revision == self.rev + 1
            self.rev = r.revision
        else:
            self.b.cancel(p)
        return total

    def observe(self, key):
        raw = self.run(
            [self.exe, "request"],
            input=json.dumps(
                dict(book="orders", op="read", key=key, fields=FIELDS)
            ).encode(),
            timeout=90,
        )
        v = json.loads(raw)
        assert v["revision"] == self.rev
        return self.row(v["rows"][0])

    def close(self):
        self.b.close()


def main():
    path, job = sys.argv[1:]
    start = clock()
    db = CSV() if path == "csv" else SQL() if path == "sql" else Managed(path)
    first = db.read(KEY)
    print(json.dumps([first, clock() - start]), flush=True)
    plan = json.loads(sys.stdin.buffer.readline())
    samples = []
    accepted = []
    try:
        for item in plan["items"]:
            before = getattr(db, "requests", 0)
            start = clock()
            if job in ("read", "probe"):
                result = db.read(item)
            elif job == "batch":
                result = db.batch(item)
            elif job == "filter":
                result = db.find()
            elif job == "preview":
                result = db.trial([item], False)
            elif job == "dynamic":
                total = db.trial(accepted + [item], False)
                take = total >= plan["floor"]
                if take:
                    accepted.append(item)
                result = [total, take]
            else:
                prior = db.batch([k for k, d in item]) if job == "days" else []
                total = db.trial(item, True)
                result = [total, db.rev, prior]
            elapsed = clock() - start
            entry = dict(
                ns=elapsed, value=result, requests=getattr(db, "requests", 0) - before
            )
            if job in ("commit", "serial", "days"):
                key = item[0][0]
                start = clock()
                after = db.read(key)
                entry["cross_ns"] = clock() - start
                start = clock()
                same = db.read(key)
                entry["same_ns"] = clock() - start
                assert after == same == db.observe(key)
                entry["after"] = after
            samples.append(entry)
        print(
            json.dumps(
                dict(samples=samples, requests=getattr(db, "requests", 0)),
                separators=(",", ":"),
            ),
            flush=True,
        )
    finally:
        db.close()


if __name__ == "__main__":
    main()
