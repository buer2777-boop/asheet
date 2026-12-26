from common import ROOT, EXE, write, SEED
from pathlib import Path
from statistics import median
import sys
import subprocess
import json
import psutil
import random
import platform
import hashlib
import datetime
import sqlite3
from importlib.metadata import version

out = Path(sys.argv[1])
exe = EXE.parent / "examples/benchmark_v1.exe"


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def cmd(s):
    return subprocess.check_output(s.split()).decode().strip()


meta = dict(
    start=datetime.datetime.now().astimezone().isoformat(),
    host=platform.platform(),
    cpu=platform.processor(),
    ram=psutil.virtual_memory().total,
    python=sys.version,
    rust=cmd("rustc -V"),
    commit=cmd("git rev-parse HEAD"),
    sqlite=sqlite3.sqlite_version,
    packages={
        p: version(p) for p in ["pandas", "duckdb", "openpyxl", "tiktoken", "psutil"]
    },
    hashes={
        p.name: sha(p)
        for p in [EXE, exe, ROOT / "Cargo.lock", *Path(__file__).parent.glob("*.rs")]
    },
)
write(out / "environment.json", meta)
groups = {}
for i in range(5):
    with (out / f"engine-{i}.jsonl").open("x") as f:
        p = subprocess.Popen([exe, str(i)], stdout=f)
        proc = psutil.Process(p.pid)
        peak = 0
        while p.poll() is None:
            try:
                peak = max(peak, proc.memory_info().peak_wset)
            except psutil.NoSuchProcess:
                break
            try:
                p.wait(0.02)
            except subprocess.TimeoutExpired:
                pass
        assert p.wait() == 0
    records = [
        json.loads(line)
        for line in (out / f"engine-{i}.jsonl").read_text().splitlines()
    ]
    assert len(records) == 40
    for v in records:
        assert len(v["ns"]) == 30
        groups.setdefault((v["n"], v["sums"], v["op"]), []).append(v["ns"])
    write(out / f"peak-{i}.json", peak)
rng = random.Random(SEED)
summary = []
for key, b in sorted(groups.items()):
    assert len(b) == 5
    samples = sorted(sum(b, []))
    boot = sorted(median(sum(rng.choices(b, k=5), [])) for _ in range(2000))
    summary.append(
        dict(
            n=key[0],
            sums=key[1],
            op=key[2],
            median_us=median(samples) / 1000,
            p95_us=samples[142] / 1000,
            ci_us=[boot[49] / 1000, boot[1949] / 1000],
        )
    )
write(out / "engine.json", summary)
