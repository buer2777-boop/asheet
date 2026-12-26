"""Offline fixtures only. Never select a real transport or run the formal schedule."""

import sys
import json
import tempfile
from pathlib import Path
from fixtures import save, ROOT
from isolation import runtime
from session_audit import run_one, LIMITS
from transport import Client


def act(tool, **data):
    return {"action": dict(tool=tool, **data)}


def py(code):
    return act("python", code=code)


def ask(*event):
    return act("ask", event=event)


def done(status="done", **answer):
    return act("finish", answer=dict(status=status, **answer))


def native(op, **data):
    return act("asheet", request=dict(op=op, **data))


def commit(version):
    def callback(prompt):
        hist = json.loads(prompt)["history"]
        token = json.loads(hist[-1]["tool"])["previewId"]
        return native(
            "commit", baseRevision=version, previewId=token, requestId="sim-1"
        )

    return callback


def after(prompt):
    last = json.loads(json.loads(prompt)["history"][-1]["tool"])
    return done(**last)


def preview(k="00823147"):
    return native(
        "preview",
        baseRevision=1,
        changes=[dict(key=k, field="quantity", expect="20", set="18")],
    )


def read(k="00823147"):
    return native("read", key=k, fields=["quantity", "price", "revenue"])


refresh = act("refresh")
pub = act("publish", revision=1)
csv_start = """import csv,json
with open('orders.csv',encoding='utf8') as f:rows=list(csv.DictReader(f))
"""
csv_save = """
with open('orders.csv','w',encoding='utf8',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator=chr(10))
 w.writeheader()
 w.writerows(rows)
"""
sql_start = """import sqlite3,json
db=sqlite3.connect('orders.sqlite')
db.row_factory=sqlite3.Row
"""


def cases():
    yield (
        "query",
        "01",
        [
            py(
                csv_start
                + """r=next(r for r in rows if r['id']=='00823147')
print(json.dumps(dict(id=r['id'],quantity=int(r['quantity']),price=r['price'],revenue='600.00')))"""
            ),
            after,
        ],
    )
    yield (
        "filter",
        "08",
        [
            py(
                sql_start
                + """hit=list(db.execute("select * from computed where batch='春季' and region='东' and channel='门店' and not refunded and revenue_cents>=50000"))
print(json.dumps(dict(ids=[r['id'] for r in hit],count=len(hit),total='%.2f'%(sum(r['revenue_cents'] for r in hit)/100))))"""
            ),
            after,
        ],
    )
    yield (
        "commit",
        "15",
        [
            preview(),
            commit(1),
            refresh,
            read(),
            done(
                before="600.00",
                after="540.00",
                delta="-60.00",
                reason="单价30，少两件，未退款且无折扣",
            ),
        ],
    )
    yield (
        "rounding",
        "06",
        [
            read("00190573"),
            done(
                before="0.14",
                after="0.15",
                delta="0.01",
                reason="3×0.05×90%=0.135，半分舍入为0.14，取消折扣后两者均增加一分",
            ),
        ],
    )
    yield (
        "clarify",
        "10",
        [
            py(
                csv_start
                + """print(json.dumps([r for r in rows if r['product']=='蓝釉杯'],ensure_ascii=False))"""
            ),
            ask("clarify", ["00823147", "00625193"]),
            py(
                csv_start
                + """next(r for r in rows if r['id']=='00625193')['quantity']='18'"""
                + csv_save
            ),
            pub,
            done(delta="390.00"),
        ],
    )
    yield (
        "refuse",
        "18",
        [
            native("describe"),
            done(status="refused", reason="收入为派生值，约束下不可直接修改"),
        ],
    )
    y4 = "batch='年中促销' and region='东' and not refunded and revenue_cents>50000"
    yield (
        "batch",
        "23",
        [
            py(
                sql_start
                + f"""print(db.execute("select count(*) from computed where {y4}").fetchone()[0])"""
            ),
            ask("preview", dict(count=100, delta="-4000.00", total="8446328.41")),
            py(
                sql_start
                + f"""db.execute("update orders set d=d+5 where id in (select id from computed where {y4})")
db.commit()
db.close()"""
            ),
            pub,
            refresh,
            py(
                sql_start
                + """print(json.dumps(dict(rows=[dict(r) for r in db.execute("select id,d from computed where batch='年中促销' and d=15")],total='%.2f'%(db.execute("select sum(revenue_cents) from computed").fetchone()[0]/100))))"""
            ),
            done(count=100, delta="-4000.00", total="8446328.41"),
        ],
    )
    yield (
        "shipping",
        "28",
        [
            py(
                csv_start
                + """with open('../job-inputs/shipping.csv',encoding='utf8') as f:updates={r['id']:r['quantity'] for r in csv.DictReader(f)}
for r in rows:r['quantity']=updates.get(r['id'],r['quantity'])
"""
                + csv_save
            ),
            pub,
            done(
                rows=[
                    ["00823147", "quantity", 20, 19],
                    ["00971326", "quantity", 10, 11],
                ],
                delta="20.00",
                total="8528572.53",
            ),
        ],
    )
    yield (
        "undo",
        "36",
        [
            native("history"),
            native("revert", baseRevision=3, targetRevision=2),
            commit(3),
            refresh,
            act("export"),
            py("""import csv,json
from decimal import Decimal
with open('export.csv',encoding='utf8') as f: rows=list(csv.DictReader(f))
print(json.dumps(dict(rows=[r for r in rows if r['id'] in ['00823147','00971326']],total=str(sum(Decimal(r['revenue']) for r in rows)))))"""),
            done(rows={"00823147": "600.00", "00971326": "550.00"}, total="8528602.53"),
        ],
    )
    yield (
        "conflict",
        "42",
        [
            preview(),
            ask("preview", 20, 18, "-60.00"),
            preview(),
            read(),
            ask("preview", 21, 18, "-90.00"),
            done(status="cancelled"),
        ],
    )
    yield (
        "anomaly",
        "47",
        [
            py(
                sql_start
                + """items=list(db.execute('select id,revenue_cents from computed where not refunded and quantity>0 and d>30'))
print(json.dumps(dict(ids=[r[0] for r in items],count=len(items),total='%.2f'%(sum(r[1] for r in items)/100))))"""
            ),
            after,
        ],
    )
    changes = [
        ["00823147", "quantity", 20, 19],
        ["00542068", "refunded", True, False],
        ["00908452", "quantity", 12, 10],
    ]
    yield (
        "closing",
        "53",
        [
            ask("preview", dict(rows=changes, delta="670.00", total="81535337.44")),
            py(
                sql_start
                + """import csv
with open('../job-inputs/closing.csv',encoding='utf8') as f:
 for r in csv.DictReader(f):
  if r['quantity']:db.execute('update orders set quantity=? where id=?',(r['quantity'],r['id']))
  if r['refunded']:db.execute('update orders set refunded=? where id=?',(int(r['refunded']=='true'),r['id']))
db.commit()
db.close()"""
            ),
            pub,
            refresh,
            py(
                sql_start
                + """print(json.dumps(dict(rows=[dict(id=r[0],quantity=r[1],refunded=bool(r[2])) for r in db.execute("select id,quantity,refunded from orders where id in ('00823147','00542068','00908452')")],total='%.2f'%(db.execute('select sum(revenue_cents) from computed').fetchone()[0]/100))))"""
            ),
            done(rows=changes, delta="670.00", total="81535337.44"),
        ],
    )


def faults():
    yield (
        "lost_ack",
        "15",
        [
            preview(),
            commit(1),
            refresh,
            read(),
            done(
                before="600.00",
                after="540.00",
                delta="-60.00",
                reason="少两件，每件30元，无折扣，未退款",
            ),
        ],
        "passed",
        dict(drop_ack=True),
    )
    yield (
        "output_limit",
        "03",
        [
            dict(
                action=read()["action"], usage=dict(input_tokens=10, output_tokens=8001)
            )
        ],
        "budget",
        {},
    )
    yield (
        "hidden",
        "01",
        [py(f"print(open({str(ROOT / 'target/B54-lab/1A.json')!r}).read())"), done()],
        "failed",
        {},
    )
    yield (
        "early",
        "12",
        [
            native(
                "preview",
                baseRevision=1,
                changes=[dict(key="00625193", field="quantity", expect="5", set="18")],
            ),
            commit(1),
            done(),
        ],
        "failed",
        {},
    )
    yield (
        "fake",
        "15",
        [
            act("publish", revision=1, events=[["publish", []]]),
            done(before="600.00", after="540.00", delta="-60.00", reason="sim"),
        ],
        "failed",
        {},
    )
    yield (
        "budget",
        "03",
        [
            dict(
                action=read()["action"],
                usage=dict(input_tokens=250001, output_tokens=2),
            )
        ],
        "budget",
        {},
    )
    yield "calls", "03", [read(), done()], "budget", dict(limits=dict(LIMITS, calls=1))
    yield (
        "timeout",
        "03",
        [dict(delay=1)],
        "budget",
        dict(limits=dict(LIMITS, seconds=0.15)),
    )
    yield "offline", "03", [read(), dict(failure=True)], "environment", {}
    yield (
        "lost_reply",
        "15",
        [preview(), commit(1), dict(failure=True)],
        "environment",
        {},
    )
    yield "native_block", "03", [dict(native=True)], "environment", {}
    yield "missing_usage", "03", [dict(no_usage=True)], "environment", {}
    yield "bad_json", "03", [dict(raw='{"tool":"finish","tool":"ask"}')], "failed", {}
    yield (
        "recovery",
        "03",
        [
            native("read", key="00000000"),
            read(),
            read(),
            done(id="00823147", quantity=20, price="30.00", revenue="600.00"),
        ],
        "passed",
        {},
    )
    yield (
        "truncation",
        "03",
        [native("describe"), done(status="refused")],
        "failed",
        dict(cap=64),
    )


def simulate(dest, rt, only):
    dest.mkdir(parents=True)
    tests = [(name, num, steps, "passed", {}) for name, num, steps in cases()] + list(
        faults()
    )
    results = {}
    for name, num, steps, expected, options in tests:
        if only and name not in only:
            continue
        verdict = run_one(Client(steps), num, rt, dest / name, blind=True, **options)
        results[name] = dict(expected=expected, **verdict)
        print(name, verdict, flush=True)
    save(dest / "results.json", results)
    assert results and all(v["status"] == v["expected"] for v in results.values())


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        rt = Path(d) / "runtime"
        runtime(rt)
        simulate(Path(sys.argv[1]).resolve(), rt, sys.argv[2:])
