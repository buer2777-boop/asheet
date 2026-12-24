import hashlib
import json
import random
import statistics
import time
import subprocess
import sys
import platform
from pathlib import Path
import psutil
import tiktoken
from importlib.metadata import version

root = Path(__file__).resolve().parents[2]
out = root / "target/m4"
out.mkdir(exist_ok=True, parents=True)
exe = root / "target/release/asheet.exe"
program = root / "target/release/examples/format_m4.exe"
enc = tiktoken.get_encoding("o200k_base")
rules = (root / "examples/sales.asheet").read_text(encoding="utf8")
rules = rules.split("@data\n")[0] + "@data\n{rows}@formula" + rules.split("@formula")[1]


def write(p, s):
    p.write_bytes(s.encode())


write(out / "rules.txt", rules)


def stats(values):
    return {"median": statistics.median(values), "p95": sorted(values)[-1]}


def run(cmd):
    start = time.perf_counter_ns()
    p = psutil.Popen(cmd, stdout=subprocess.PIPE)
    peak = 0
    while p.poll() is None:
        try:
            peak = max(peak, p.memory_info().peak_wset)
        except psutil.NoSuchProcess:
            break
        time.sleep(0.001)
    assert p.wait() == 0
    return p.stdout.read().decode(), (time.perf_counter_ns() - start) / 1e6, peak


def dumps(x):
    return json.dumps(x, separators=(",", ":"), ensure_ascii=False)


def make(n):
    rng = random.Random(20261224)
    rows = [
        ["001", "产品 A", "100", "20.00"],
        ["002", "产品 B", "200", "30.00"],
        ["003", "产品 C", "300", "40.00"],
    ]
    for i in range(4, n + 1):
        cents = rng.randint(1, 50000)
        rows.append(
            [
                f"{i:06}",
                f"产品 {i}",
                str(rng.randint(1, 999)),
                f"{cents // 100}.{cents % 100:02}",
            ]
        )
    return rows


def serialize(rows, kind):
    if kind in ("asheet", "csv"):
        data = "".join(",".join(r) + "\n" for r in rows)
        return data, rules.replace("{rows}", data) if kind == "asheet" else data

    def line(i, row):
        if kind == "compact":
            return dumps(row)
        return dumps(
            [{"address": f"{k}{i}", "value": v} for k, v in zip("ABCD", row)]
            + [{"address": f"E{i}", "formula": f"=C{i}*D{i}"}]
        )

    data = "[\n" + ",\n".join(line(i, r) for i, r in enumerate(rows, 2)) + "\n]"
    return data, '{"rules":' + dumps(rules) + ',"rows":' + data + "}"


result = {
    "os": platform.platform(),
    "cpu": platform.processor(),
    "seed": 20261224,
    "engine": json.loads(subprocess.check_output([exe, "version", "--json"])),
    "python": sys.version.split()[0],
    "tokenizer": "o200k_base",
    "tiktoken": version("tiktoken"),
    "executableBytes": exe.stat().st_size,
    "lock": hashlib.sha256((root / "Cargo.lock").read_bytes()).hexdigest(),
    "runs": [],
}
for n in [100, 10000, 100000]:
    rows = make(n)
    expected = sum(int(r[2]) * int(r[3].replace(".", "")) for r in rows)
    for kind in ["asheet", "csv", "compact", "cells"]:
        data, doc = serialize(rows, kind)
        path = out / f"{n}.{kind}"
        write(path, doc)
        extra = rules if kind == "csv" else ""
        original = len(doc.encode())
        changed = (
            doc.replace('"200","30.00"', '"180","30.00"', 1)
            .replace("产品 B,200,", "产品 B,180,", 1)
            .replace('"C3","value":"200"', '"C3","value":"180"', 1)
        )
        diff = sum(x != y for x, y in zip(doc.splitlines(), changed.splitlines()))
        assert diff == 1
        write(out / "rewrite.tmp", changed)
        records = []
        peaks = []
        for _ in range(3):
            raw, _, peak = run([program, path, out / "rules.txt"])
            rows_out = [line.split() for line in raw.splitlines()]
            assert len(rows_out) == 8 and all(
                int(v.replace(".", "")) == expected for _, _, v in rows_out
            )
            records.append(rows_out)
            peaks.append(peak)
        m = {
            "rows": n,
            "kind": kind,
            "dataBytes": len(data.encode()),
            "deliveryBytes": original + len(extra.encode()),
            "tokens": len(enc.encode_ordinary(doc)) + len(enc.encode_ordinary(extra)),
            "rewriteBytes": (out / "rewrite.tmp").stat().st_size,
            "diffLines": diff,
            "peakBytes": max(peaks),
            "failed": 0,
        }
        for idx, k in enumerate(["parseUs", "fullUs"]):
            m["first" + k] = stats([int(r[0][idx]) for r in records])
            m["warm" + k] = stats([int(pair[idx]) for r in records for pair in r[3:]])
        result["runs"].append(m)
        print(n, kind, m["warmparseUs"], flush=True)
        Path(__file__).with_name("formats.json").write_text(
            json.dumps(result, indent=2)
        )
