"""First and repeated fresh processes on the development host."""

import json
import platform
import sqlite3
import statistics
import subprocess
import time
from pathlib import Path
import psutil

root = Path(__file__).resolve().parents[2]
folder = root / "dist/asheet-win-x64"


def measure():
    start = time.perf_counter()
    p = psutil.Popen(
        [folder / "asheet.exe", "calculate", folder / "sales.asheet"],
        stdout=subprocess.PIPE,
    )
    peak = 0
    while p.poll() is None:
        try:
            peak = max(peak, p.memory_info().peak_wset)
        except psutil.NoSuchProcess:
            break
    result = json.loads(p.stdout.read())
    assert p.wait() == 0 and result["summary"]["total_revenue"] == "20000.00"
    return dict(ms=1000 * (time.perf_counter() - start), sampledPeak=peak)


samples = [measure() for _ in range(16)]
times = [x["ms"] for x in samples[1:]]
report = dict(
    os=platform.platform(),
    python=platform.python_version(),
    pythonSQLite=sqlite3.sqlite_version,
    zipBytes=(root / "dist/asheet-win-x64.zip").stat().st_size,
    files={p.name: p.stat().st_size for p in folder.iterdir() if p.is_file()},
    licensesBytes=sum(p.stat().st_size for p in (folder / "licenses").iterdir()),
    first=samples[0],
    median=statistics.median(times),
    p95=max(times),
    repeats=samples[1:],
)
Path(__file__).with_suffix(".json").write_text(json.dumps(report, indent=2))
