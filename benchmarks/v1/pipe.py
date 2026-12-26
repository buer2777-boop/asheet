"""Measure interactive round trips including request and response JSON."""

from common import sales, sheet, money, SEED, EXE, dump, write, cli
import os
from pathlib import Path
import tempfile
import random
import time
import subprocess
import sys
import json
from statistics import median


def run(path, rows, mode, managed):
    args = [] if managed else [path]
    env = {**os.environ, "ASHEET_HOME": str(path.parent)}
    extra = {"book": "bench"} if managed else {}
    indices = random.Random(SEED).choices(
        range(len(rows)), k=1000 if mode == "session" else 30
    )
    times = []
    start = time.perf_counter_ns()
    if mode == "session":
        p = subprocess.Popen(
            [EXE, "session", *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=env,
        )
    try:
        for i in indices:
            k, _, q, c = rows[i]
            data = (
                dump(dict(op="read", key=k, fields=["revenue"], **extra)).encode()
                + b"\n"
            )
            if mode == "session":
                p.stdin.write(data)
                p.stdin.flush()
                r = json.loads(p.stdout.readline())["result"]
            else:
                r = json.loads(
                    subprocess.check_output(
                        [EXE, "request", *args], input=data, env=env
                    )
                )
            times.append(time.perf_counter_ns() - start)
            assert r["rows"] == [dict(id=k, revenue=money(q * c))]
            start = time.perf_counter_ns()
    finally:
        if mode == "session":
            p.stdin.close()
            assert p.wait(10) == 0
    return dict(
        n=len(rows),
        mode=mode,
        managed=managed,
        first_ms=times[0] / 1e6,
        next29_median_us=median(times[1:30]) / 1000,
        total30_ms=sum(times[:30]) / 1e6,
        total_ms=sum(times) / 1e6,
        ns=times,
    )


with tempfile.TemporaryDirectory() as d:
    records = []
    for n in [100, 10000, 100000]:
        home = Path(d) / str(n)
        home.mkdir()
        path = home / "file.asheet"
        rows = list(sales(n))
        path.write_bytes(sheet(rows).encode())
        cli(home, "import", path, "--book", "bench")
        for managed in [False, True]:
            for trial in range(3):
                for mode in (
                    ["session", "request"] if trial % 2 else ["request", "session"]
                ):
                    records.append(run(path, rows, mode, managed))
    write(Path(sys.argv[1]) / "pipe.json", records)
