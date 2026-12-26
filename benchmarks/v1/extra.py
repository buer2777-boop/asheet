from common import SEED, EXE, sales, sheet, money, dump, write, cli, header, rules
import tempfile
import random
import subprocess
import sys
import json
import sqlite3
from pathlib import Path
from statistics import median


def reuse(home, n):
    rows = list(sales(n))
    indices = random.Random(SEED).choices(range(n), k=1000)
    data = home / "input.asheet"
    keys = home / "keys.json"
    data.write_bytes(sheet(rows).encode())
    keys.write_bytes(dump([rows[i][0] for i in indices]).encode())
    r = json.loads(
        subprocess.check_output([EXE.parent / "examples/reuse_v1.exe", data, keys])
    )
    assert r.pop("values") == [money(rows[i][2] * rows[i][3]) for i in indices]
    r.update(
        n=n,
        group="session",
        median_us=median(r["ns"]) / 1000,
        cumulative_ms={
            str(i): (r["init_ns"] + sum(r["ns"][:i])) / 1e6 for i in [1, 10, 100, 1000]
        },
    )
    return r


def fault(home):
    data = home / "test.asheet"
    data.write_bytes(sheet(sales(100)).encode())
    cli(home, "import", data, "--book", "test")

    def ask(op, error=None, **kw):
        return cli(home, "request", q=dict(op=op, book="test", **kw), error=error)

    old = ask("describe")
    key, p, q, c = next(sales(100))
    args = dict(
        baseRevision=1,
        changes=[dict(key=key, field="quantity", expect=str(q), set="0")],
    )
    v = ask("preview", **args)
    tx = dict(previewId=v["previewId"], requestId="fault", baseRevision=1)
    db = sqlite3.connect(home / "books.sqlite3")
    db.execute(
        "CREATE TRIGGER fail BEFORE INSERT ON requests BEGIN SELECT RAISE(ABORT,'injected'); END"
    )
    db.commit()
    error = ask("commit", "STORAGE_ERROR", **tx)
    assert ask("describe") == old
    assert db.execute("select count(*) from revisions").fetchone() == (1,)
    assert db.execute("select count(*) from requests").fetchone() == (0,)
    db.execute("DROP TRIGGER fail")
    db.commit()
    db.close()
    assert ask("commit", **tx)["revision"] == 2
    assert ask("commit", **tx)["revision"] == 2
    assert ask("describe")["revision"] == 2
    return dict(
        injection="abort receipt insert",
        code=error["code"],
        revisionsAfterFailure=1,
        receiptsAfterFailure=0,
        revisionAfterTwoRetries=2,
    )


def limits(home):
    path = home / "million.asheet"
    with path.open("w", encoding="utf8", newline="") as f:
        f.write(header + "@data\n")
        for i in range(1_000_000):
            f.write(f"{i:07},X,1,1.00\n")
        f.write(rules)
    v = cli(home, "describe", path, error="LIMIT_EXCEEDED")
    return dict(rows=1000000, bytes=path.stat().st_size, diagnostic=v)


if __name__ == "__main__":
    out = Path(sys.argv[1])
    with tempfile.TemporaryDirectory() as d:
        home = Path(d)
        write(out / "session.json", [reuse(home, n) for n in [100, 10000, 100000]])
        write(out / "fault.json", fault(home))
        write(out / "limits.json", limits(home))
