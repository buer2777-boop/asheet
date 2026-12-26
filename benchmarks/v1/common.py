import csv
import io
import json
import random
import subprocess
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EXE = ROOT / "target/release/asheet.exe"
sys.path.insert(0, str(ROOT / "target/v1-libs"))
if not __debug__:
    raise RuntimeError("Assertions required")
SEED = 261226
header = (ROOT / "examples/sales.asheet").read_text(encoding="utf8").split("@data")[0]
rules = "@formula\nrevenue = quantity * price\n@summary\ntotal_revenue = SUM(revenue)\n"


def money(c):
    return ("-" if c < 0 else "") + f"{abs(c) // 100}.{abs(c) % 100:02}"


def sales(n, seed=SEED):
    r = random.Random(seed)
    for i in range(n):
        yield (
            f"{i + 1:07}",
            f"产品{r.randrange(100):02}",
            r.randint(1, 200),
            r.randint(1, 99999),
        )


def table(rows):
    s = io.StringIO()
    csv.writer(s, lineterminator="\n").writerows(
        (k, p, q, money(c)) for k, p, q, c in rows
    )
    return s.getvalue()


def sheet(rows):
    return header + "@data\n" + table(rows) + rules


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def cli(home, *args, q=None, error=None):
    p = subprocess.run(
        [EXE, *args],
        capture_output=True,
        input=dump(q).encode() if q else None,
        env={**os.environ, "ASHEET_HOME": str(home)},
        timeout=120,
    )
    v = json.loads(p.stderr if p.returncode else p.stdout)
    assert (
        (p.returncode == 1 and v.get("code") == error) if error else p.returncode == 0
    ), v
    return v


def write(path, obj):
    with path.open("x", encoding="utf8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
