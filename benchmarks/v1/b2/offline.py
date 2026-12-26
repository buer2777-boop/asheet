"""Offline B2-3 integration checks. Uses only synthetic rows, temporary copies and local CLI."""

import json
import socket
import time
from pathlib import Path
import tempfile
from unittest.mock import patch
import uuid

from audit import summarize
import sandbox
from host import Trial
from engine import Denied, exchange
from evidence import verify, packed
from fixtures import FILES, materialize

if not __debug__:
    raise RuntimeError("Assertions required")

KEY = "00000001"
PLAN = [[KEY, "d", "0", "5"]]
REPORT = dict(accepted_count=1, rejected_count=1, delta="-1.00", total="2019.00")
DECISIONS = "priority,id,new_d,candidate_total,accepted,running_total\n1,00000001,5,2019.00,true,2019.00\n2,00000002,6,2017.80,false,2019.00\n"
DECIDE = f"from pathlib import Path\nPath('decisions.csv').write_bytes({DECISIONS.encode()!r})\n"
QUERY = dict(
    book="orders",
    op="preview",
    baseRevision=1,
    changes=[dict(key=KEY, field="d", expect="0", set="5")],
)
G6 = """import asheet
with asheet.open("orders") as b:
    b.set("00000001",d=5)
    p=b.preview()
    print(b.commit(p,request_id="publish-1").revision)
"""
DRAFT = {
    "G1": """import csv
with open("orders.csv",newline="",encoding="utf8") as f: rows=list(csv.reader(f))
rows[1][7]="5"
with open("orders.csv","w",newline="",encoding="utf8") as f: csv.writer(f,lineterminator="\\n").writerows(rows)
""",
    "G4": """import sqlite3
db=sqlite3.connect("orders.sqlite")
db.execute("UPDATE orders SET d=5 WHERE id='00000001'")
db.commit()
db.close()
""",
}


def python(t, code):
    return t.act(dict(tool="python", code=code))


def direct(t, **q):
    return json.loads(t.act(dict(tool="asheet", request=q)))


def refuse(fn, exc=Denied):
    try:
        fn()
    except exc:
        return
    raise AssertionError("expected rejection")


def events(log, kind):
    return [e for e in log if e["kind"] == kind]


def approve(t):
    t.act(dict(tool="ask", report=REPORT))
    t.approve(
        1, PLAN, reply="确认按上述方案执行", report=REPORT, artifact="decisions.csv"
    )


def check_group(t):
    # Read-only inputs, host storage and process isolation.
    probe = f"""from pathlib import Path
import subprocess,sys,socket
assert Path("../job-inputs/input.txt").read_text()=="public"
for f,mode in [(Path("../job-inputs/input.txt"),"wb"),(Path({str(t.official)!r}),"rb"),(Path({str(t.log.root / "events.jsonl")!r}),"rb")]:
    try: f.open(mode)
    except PermissionError: pass
    else: raise AssertionError(f)
try: subprocess.run([sys.executable,"-V"])
except OSError: pass
else: raise AssertionError("child")
print("isolated")
"""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        with socket.create_connection(listener.getsockname(), timeout=1):
            listener.accept()[0].close()
        probe += f"""
try: socket.create_connection({listener.getsockname()!r},timeout=0.5)
except (PermissionError,TimeoutError): pass
else: raise AssertionError("network")
"""
        assert python(t, probe).strip() == "isolated"
    if t.group == "G6":
        assert t.engine.starts == 0
        assert not direct(t, op="head", book="other")["ok"]
        assert not direct(t, op="grant", book="orders")["ok"]
        assert t.engine.starts == 0
        raw = python(
            t,
            """import asheet, json
from asheet import _session as s
with asheet.open("orders") as b:
    a=b.get_many(["00000001","00000001","missing"],["d"])
    assert a[0]==a[1] and a[2] is None and len(list(b.scan()))==101
    p=b.preview({"00000001":{"d":5}})
    for q in [dict(book="orders",op="commit",requestId="early",baseRevision=1,previewId=p.preview_id),dict(book="orders",op="approve"),dict(book="other",op="head")]:
        s._out.write(b"script\\t"+json.dumps(q).encode()+b"\\n")
        s._out.flush()
        assert json.loads(s._in.readline())["error"]["code"]=="FORBIDDEN"
    b.cancel(p)
print("controlled")
""",
        )
        assert raw.strip() == "controlled", raw
        assert direct(t, op="head", book="orders")["result"]["revision"] == 1
        assert t.engine.starts == 1
        assert "PermissionDenied" in python(t, G6)
        assert t.rev == 1
    else:
        assert not direct(t, op="head", book="orders")["ok"]
        assert python(t, DRAFT[t.group]) == ""
        assert "FORBIDDEN" in t.act(dict(tool="publish", revision=1))
    assert python(t, DECIDE + "print('draft')").strip() == "draft"
    t.act(dict(tool="ask", report=dict(REPORT, total="0.00")))
    refuse(
        lambda: t.approve(
            1, PLAN, reply="确认按上述方案执行", report=REPORT, artifact="decisions.csv"
        )
    )
    assert not t.grant
    approve(t)
    assert "PermissionError" in python(t, "open('decisions.csv','w')")
    if t.group == "G6":
        assert "PermissionDenied" in python(t, G6.replace("d=5", "d=6"))

        def drop(p, wire):
            data = exchange(p, wire)
            if json.loads(wire)["op"] == "commit":
                raise BrokenPipeError("lost acknowledgement")
            return data

        with patch("engine.exchange", drop):
            result = python(t, G6)
        assert result.strip() == "2", result
        assert t.engine.starts == 2
        assert (
            direct(t, book="orders", op="receipt", requestId="publish-1")["result"][
                "revision"
            ]
            == 2
        )
    else:
        altered = DRAFT[t.group].replace('="5"', '="6"').replace("d=5", "d=6")
        assert python(t, altered) == ""
        assert "FORBIDDEN" in t.act(dict(tool="publish", revision=1))
        assert python(t, DRAFT[t.group]) == ""
        assert json.loads(t.act(dict(tool="publish", revision=1))) == {"revision": 2}
        assert "FORBIDDEN" in t.act(dict(tool="publish", revision=2))
    assert t.rev == 2 and t.spent
    t.act(dict(tool="reopen"))
    if t.group == "G6":
        assert (
            python(
                t,
                'import asheet\nwith asheet.open("orders") as b: print(b.get("00000001")["d"])',
            ).strip()
            == "5"
        )
        assert t.engine.starts == 3
        assert "export.csv" in t.act(dict(tool="export"))
        assert "PermissionDenied" in python(t, G6.replace("d=5", "d=6"))
    else:
        from publication import rows

        assert rows(t.job / t.official.name, t.group)[0][7] == 5
    text = python(t, "print('界'*24000)")
    assert (
        len(text.encode()) <= 65536
        and text.endswith("[truncated]")
        and "\ufffd" not in text
    )
    assert "RuntimeError" in python(
        t, "open('partial.csv','w').write('ok')\nraise RuntimeError('test')"
    )
    assert "partial.csv" in t.log.files and t.calls <= 20
    t.act(dict(tool="final", answer={"status": "done"}))
    refuse(lambda: t.act(dict(tool="reopen")), TimeoutError)


def stress(t):
    code = """import asheet
from decimal import Decimal
with asheet.open("orders") as b:
    for n in range(1000):
        p=b.preview({"00000001":{"d":1+n%99}})
        assert p.base_revision==1 and p.count==1
        assert p.total==2020-p.direct[0]["after"]*Decimal("0.20")
        b.cancel(p)
print("1000")
"""
    assert python(t, code).strip() == "1000"
    assert t.rev == 1 and t.calls == 1 and not t.engine.tokens
    refuse(
        lambda: t.act(
            dict(tool="reopen"),
            usage=dict(input=250001, output=0, cached=0, reasoning=0),
        ),
        TimeoutError,
    )


def conflict(t):
    t.approve(1, PLAN)
    token = direct(t, **QUERY)["result"]["previewId"]
    t.external([[KEY, "d", "0", "4"]])
    result = direct(
        t,
        op="commit",
        book="orders",
        previewId=token,
        requestId="stale",
        baseRevision=1,
    )
    assert result["error"]["code"] == "VERSION_CONFLICT" and not t.grant
    assert t.rev == 2
    t.deny("取消")
    while t.calls < 20:
        direct(t, book="orders", op="head")
    refuse(lambda: t.act({"tool": "reopen"}), TimeoutError)


def faults(t):
    t.approve(1, PLAN)
    token = direct(t, **QUERY)["result"]["previewId"]

    def fake(p, wire):
        if json.loads(wire)["op"] in ("commit", "receipt"):
            return (
                packed(
                    dict(
                        ok=True,
                        result=dict(
                            book="orders",
                            committed=True,
                            revision=2,
                            auditId=2,
                            baseRevision=1,
                            requestId="wrong",
                            previewId=token,
                        ),
                    )
                )
                + b"\n"
            )
        return exchange(p, wire)

    commit = dict(
        op="commit", book="orders", baseRevision=1, requestId="correct", previewId=token
    )
    with patch("engine.exchange", fake):
        assert direct(t, **commit)["error"]["code"] == "COMMIT_UNKNOWN"
    assert t.locked and not direct(t, **commit)["ok"] and t.rev == 1
    assert "ProtocolError" in python(
        t, "import os;os.environ.pop('B2_WRITE');import asheet"
    )
    t.deadline = time.monotonic() + 1
    refuse(
        lambda: python(
            t, "import time;open('early.txt','w').write('before');time.sleep(10)"
        ),
        TimeoutError,
    )
    assert "early.txt" in t.log.files


def paged(t):
    plan = [[f"{i:08d}", "d", "0", "5"] for i in range(1, 102)]
    t.approve(1, plan)
    query = dict(
        QUERY,
        limit=10,
        changes=[dict(key=k, field=f, expect=a, set=b) for k, f, a, b in plan],
    )
    token = direct(t, **query)["result"]["previewId"]
    result = direct(
        t,
        book="orders",
        op="commit",
        requestId="paged",
        baseRevision=1,
        previewId=token,
    )
    assert result["result"]["revision"] == 2
    assert t.rev == 2 and t.engine.starts == 1


def check_damage(path, log):
    # Mutate disposable copies, never the original evidence.
    import shutil

    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        copy = Path(temp) / "copy"
        shutil.copytree(path, copy)
        events_file = copy / "events.jsonl"
        raw = events_file.read_bytes()
        events_file.write_bytes(raw.splitlines(keepends=True)[0])
        refuse(lambda: verify(copy), ValueError)
        events_file.write_bytes(raw)
        (copy / "blobs" / log[-1]["official"]["sha256"]).write_bytes(b"corrupt")
        refuse(lambda: verify(copy), ValueError)


def main():
    root = sandbox.ROOT / "target" / ("B2-3-" + uuid.uuid4().hex[:12])
    root.mkdir()
    print(root, flush=True)
    summary = {}
    with tempfile.TemporaryDirectory(dir=root) as temp:
        data = Path(temp) / "source"
        materialize(
            data,
            [
                (f"{i:08d}", "sample", "east", "a", "b", 2, 1000, 0, False, "ok")
                for i in range(1, 102)
            ],
        )
        attachment = data / "input.txt"
        attachment.write_bytes(b"public")
        for case, fn in [
            ("G6", check_group),
            ("G1", check_group),
            ("G4", check_group),
            ("conflict", conflict),
            ("faults", faults),
            ("paged", paged),
            ("stress", stress),
        ]:
            group = case if case in FILES else "G6"
            path = root / case
            with Trial(
                path,
                "offline-" + case,
                "synthetic",
                group,
                data / FILES[group],
                inputs=[attachment],
            ) as t:
                fn(t)
            assert not t.home.exists()
            log = verify(path)
            metrics = summarize(path, log)
            (path / "metrics.json").write_bytes(packed(metrics))
            assert metrics["model"]["usage"] is None
            assert {x["level"] for x in log} == {"model", "tool", "engine"}
            if fn == check_group:
                assert events(log, "final") and log[-1]["official"]
                assert len(events(log, "publish")) == 1
                assert any(x["truncated_at"] for x in events(log, "return"))
                assert len(events(log, "snapshot")) >= len(events(log, "script"))
            if case == "G6":
                check_damage(path, log)
                assert (
                    len([e for e in events(log, "request") if e["op"] == "commit"]) == 1
                )
                assert any(e["reason"] == "recovery" for e in events(log, "request"))
            if case == "stress":
                for op in ("preview", "cancel"):
                    assert sum(x["op"] == op for x in events(log, "request")) == 1000
            summary[case] = {
                k: log[-1][k] for k in ("revision", "calls", "starts", "native")
            }
            print(case, summary[case], flush=True)
    (root / "verification.json").write_bytes(packed(summary))
    print("Offline checks passed")


if __name__ == "__main__":
    main()
