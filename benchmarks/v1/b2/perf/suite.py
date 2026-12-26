"""Non-model five-path benchmark. Fresh input copy for every process."""

import argparse
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
from time import perf_counter_ns as clock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(1, str(HERE.parents[1] / "b54"))
from fixtures import digest, FILES, EXE, packed, request  # noqa: E402
from oracle import load, revenue, total, logical, validate  # noqa: E402

RUST = ROOT / "target/release/examples/b2_perf.exe"
BIND = dict(cli="G6", session="G6", rust="G6", sql="G4", csv="G1")
SEED = 26122801
KEY = "00823147"
WRITES = {"commit", "days", "serial"}


def workloads(tables):
    rows = tables["M"]
    rng = random.Random(SEED)
    keys = [r[0] for r in rows if r[0] != KEY]
    pool = [
        r
        for r in rows
        if r[0] != KEY and r[5] > 0 and not r[8] and r[7] <= 75 and r[5] * r[6] >= 100
    ]

    def draw(n):
        return [[r[0], r[7] + rng.randint(1, 25)] for r in rng.sample(pool, n)]

    # Place the most expensive series first. All paths see identical items.
    dynamic = draw(500)
    by = {r[0]: r for r in rows}
    costs = []
    for k, d in dynamic:
        r = by[k].copy()
        r[7] = d
        costs.append(revenue(by[k]) - revenue(r))
    yield "M", "dynamic", dict(items=dynamic, floor=total(rows) - sum(costs) // 2)
    yield "M", "preview", dict(items=draw(1000))
    yield "M", "read", dict(items=rng.choices(keys, k=1000))
    batch = rng.sample(keys, 1000)
    changes = draw(1000)
    for n in (1000, 100, 10, 1):
        if n > 1:
            yield "M", "batch", dict(items=[batch[:n]])
        yield "M", "commit", dict(items=[changes[:n]])
    yield "M", "serial", dict(items=[[x] for x in draw(100)])
    days = draw(150)
    yield "M", "days", dict(items=[days[i : i + 5] for i in range(0, 150, 5)])
    for size in "SML":
        yield size, "filter", dict(items=[None] * 3)
        for _ in range(3):
            yield size, "probe", dict(items=[KEY] * 5)


def expected(rows, job, plan):
    current = [r.copy() for r in rows]
    by = {r[0]: r for r in current}

    def read(k):
        return [k, by[k][7], revenue(by[k])]

    amount = total(rows)
    rev = 1
    accepted = []
    base = read(KEY)
    checks = []
    for item in plan["items"]:
        post = None
        if job in ("read", "probe"):
            result = read(item)
        elif job == "batch":
            result = [read(k) for k in item]
        elif job == "filter":
            result = [
                [r[0], revenue(r)]
                for r in rows
                if r[2:5] == ["东", "门店", "春季"] and not r[8] and revenue(r) >= 50000
            ]
            assert len(result) == 4 and sum(x[1] for x in result) == 278000
        else:
            patch = accepted + [item] if job in ("preview", "dynamic") else item
            assert len({k for k, _ in patch}) == len(patch) <= 1000
            before = [read(k) for k, d in patch]
            candidate = amount
            for k, d in patch:
                r = by[k].copy()
                assert d != r[7]
                r[7] = d
                candidate += revenue(r) - revenue(by[k])
            if job == "dynamic":
                take = candidate >= plan["floor"]
                if take:
                    accepted.append(item)
                result = [candidate, take]
            elif job == "preview":
                result = candidate
            else:
                for k, d in patch:
                    by[k][7] = d
                rev += 1
                amount = total(current)
                assert amount == candidate
                post = read(patch[0][0])
                result = [amount, rev, before if job == "days" else []]
        checks.append([result, post])
    return base, checks, current, rev


def execute(path, job, home, plan):
    cmd = (
        [RUST, job]
        if path == "rust"
        else [sys.executable, "-B", HERE / "worker.py", path, job]
    )
    env = dict(
        os.environ,
        ASHEET_HOME=str(home),
        ASHEET_CLI=str(EXE),
        PYTHONPATH=str(ROOT / "python"),
        PYTHONUTF8="1",
    )
    payload = (packed(plan) + "\n").encode()
    start = clock()
    with subprocess.Popen(
        cmd, cwd=home, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as child:
        line = child.stdout.readline()
        cold = clock() - start
        if not line:
            raise RuntimeError(f"startup failed {cmd}")
        first, inner = json.loads(line)
        output, _ = child.communicate(payload)
        if child.returncode:
            raise RuntimeError(f"worker failed {cmd}: {child.returncode}")
    return dict(cold_ns=cold, open_read_ns=inner, first=first, **json.loads(output))


def benchmark(root, out, paths, rounds, checks=False):
    meta = json.loads((HERE.parent / "b2-4-validation.json").read_bytes())
    assert (
        digest(root / "manifest.json") == meta["manifest"]
        and digest(EXE) == meta["engine"]
    )
    manifest = json.loads((root / "manifest.json").read_bytes())
    tables = {k: load(root / "sources" / k / "logical.jsonl") for k in "SML"}
    for size, rows in tables.items():
        assert logical(rows) == manifest["sources"][size]["logical"]
    plans = list(workloads(tables))
    out.mkdir(exist_ok=True, parents=True)
    planfile = out / "plans.json"
    if not planfile.exists():
        planfile.write_bytes(packed(plans).encode())
    assert planfile.read_bytes() == packed(plans).encode()
    for rep in range(rounds):
        for idx, (size, job, plan) in enumerate(plans):
            todo = [p for p in paths if not (out / f"{rep}-{idx:02}-{p}.json").exists()]
            if checks:
                if rep == 1 and job == "dynamic":
                    todo = [p for p in todo if p == "cli"]
                elif not (rep > 0 and job == "commit" and len(plan["items"][0]) == 10):
                    continue
            if not todo:
                continue
            base, expected_steps, current, rev = expected(tables[size], job, plan)
            offset = (rep + idx) % len(todo)
            for path in todo[offset:] + todo[:offset]:
                group = BIND[path]
                src = root / "sources" / size / FILES[group]
                assert digest(src) == manifest["sources"][size]["files"][group]
                print("start", rep, idx, size, job, path, flush=True)
                with tempfile.TemporaryDirectory(dir=out) as folder:
                    home = Path(folder).resolve()
                    shutil.copyfile(src, home / src.name)
                    result = execute(path, job, home, plan)
                    assert result["first"] == base
                    for i, (sample, want) in enumerate(
                        zip(result["samples"], expected_steps, strict=True)
                    ):
                        assert packed([sample["value"], sample.get("after")]) == packed(
                            want
                        ), (job, path, i, sample, want)
                    final = logical(current)
                    if job in WRITES or job in ("dynamic", "preview"):
                        assert validate(home, group, current, rev) == final
                        if group == "G6":
                            entries = request(
                                home,
                                "history",
                                revision=rev,
                                limit=1000,
                                maxBytes=1048576,
                            )["entries"]
                            assert [e["revision"] for e in entries] == list(
                                range(rev, 0, -1)
                            )
                            for e, patch in zip(
                                entries[-2::-1] if rev > 1 else [],
                                plan["items"] if job in WRITES else [],
                                strict=True,
                            ):
                                assert sorted(
                                    (c["key"], c["field"], c["after"])
                                    for c in e["direct"]
                                ) == sorted((k, "d", str(d)) for k, d in patch)
                    else:
                        assert digest(home / src.name) == digest(src)
                    result.update(
                        path=path,
                        job=job,
                        size=size,
                        index=idx,
                        rep=rep,
                        revision=rev,
                        logical=final,
                    )
                    dest = out / f"{rep}-{idx:02}-{path}.json"
                    dest.with_suffix(".tmp").write_bytes(packed(result).encode())
                    dest.with_suffix(".tmp").replace(dest)
                    print(
                        "verified",
                        round(sum(s["ns"] for s in result["samples"]) / 1e9, 3),
                        flush=True,
                    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions required")
    cli = argparse.ArgumentParser()
    cli.add_argument("root", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("--paths", nargs="+", choices=BIND, default=list(BIND))
    cli.add_argument("--rounds", type=int, default=1)
    cli.add_argument(
        "--checks",
        action="store_true",
        help="repeat the two diagnostic workloads after round 0",
    )
    args = cli.parse_args()
    benchmark(
        args.root.resolve(),
        args.out.resolve(),
        args.paths,
        5 if args.checks else args.rounds,
        args.checks,
    )
