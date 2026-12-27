"""Controlled P0 probes only. No provider or live mode."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path
from tempfile import mkdtemp
from unittest.mock import patch

import runner
import engine
import fixtures
import host
import p0
from runner import o, plans, save, HERE

ROOT = HERE.parents[3]
EXE = ROOT / "target/p0-build/release/asheet.exe"

# Only used by the deterministic offline participant. Never part of tool help.
DISCOVER = """import asheet, json
with asheet.open("orders") as b:
    p = b.profile(["region", "batch", "channel"])
    assert all(c["complete"] for c in p["fields"].values())
    assert b.distinct("region") == p["fields"]["region"]["values"]
    print(json.dumps(p, ensure_ascii=False, separators=(",",":")))
"""
FILTER = """import asheet, json
from decimal import Decimal
with asheet.open("orders") as b:
    rows = [r for r in b.find(fields=["id","revenue"], batch="春季", channel="门店",
                              region="东", refunded=False) if r["revenue"] >= Decimal("500")]
    print(json.dumps(dict(status="done", ids=sorted(r["id"] for r in rows),
                          count=len(rows), total=format(sum(r["revenue"] for r in rows), ".2f"))))
"""


def probe(t, item, msgs, case):
    if (item["task"], item["group"]) != ("X2", "G6"):
        return runner.probe(t, item, msgs, case)

    def act(**action):
        raw = o.packed(action)
        data = t.act(o.normalize(raw, t.group), prompt=o.packed(msgs), reply=raw)
        msgs.extend([action, dict(result=data)])
        return o.strict_json(data)

    profile = act(tool="python", code=DISCOVER)
    assert profile["records"] == {"S": 100, "M": 10000, "L": 100000}[item["size"]]
    initial = list(
        o.read_csv(o.DATA / "sources" / item["row"]["source"] / "orders.csv")
    )
    for field, idx in (("region", 2), ("batch", 4), ("channel", 3)):
        assert profile["fields"][field]["values"] == list(
            dict.fromkeys(r[idx] for r in initial)
        )
    result = act(tool="python", code=FILTER)
    assert result == case["answer"]
    act(tool="final", answer=result)
    return "final"


def simulate(item, folder):
    # Bind all runtime and audit paths in this worker to the new build only.
    with (
        patch.object(runner, "materials", p0.materials),
        patch.object(engine, "OPS", engine.OPS | {"distinct", "profile"}),
        patch.object(engine, "EXE", EXE),
        patch.object(host, "EXE", EXE),
        patch.object(fixtures, "EXE", EXE),
    ):
        result = runner.session(item, folder, probe, True)
    save(folder / (item["id"] + ".json"), result)
    assert not result["errors"] and not result["requests"], result["errors"]
    if item["task"] == "X2" and item["group"] == "G6":
        log = o.verify(folder / item["id"])
        ops = [e["op"] for e in log if e["kind"] == "request" and e["call"] == 1]
        assert ops.count("profile") == ops.count("distinct") == 1 and "find" not in ops
        assert not result["metrics"]["tool"]["truncations"]
    return item["id"]


def config(items):
    files = [
        *HERE.glob("*.py"),
        *(ROOT / "python/asheet").glob("*.py"),
        *(
            HERE.parent / "office.py",
            HERE.parent / "run18.py",
            HERE.parent / "design.py",
        ),
        *(HERE.parents[1] / "b2").glob("*.py"),
        *(HERE.parents[1] / "b54").glob("*.py"),
    ]
    return dict(
        mode="offline-p0",
        engine=o.digest(EXE),
        manifest=o.digest(o.DATA / "manifest.json"),
        files={p.relative_to(ROOT).as_posix(): o.digest(p) for p in sorted(files)},
        materials={
            x["id"]: runner.sha256(o.packed(p0.materials(x))).hexdigest() for x in items
        },
    )


def main(size):
    items = plans(size)
    for item in items:
        [msg], docs = p0.materials(item)
        assert msg["task"] == item["user"] and msg["workspace"].endswith(
            docs["help.txt"]
        )
        assert (
            p0.COMMON in docs["help.txt"]
            and p0.GUIDE[item["group"]] in docs["help.txt"]
        )
    freeze = config(items)
    folder = Path(mkdtemp(prefix=f"offline-p0-{size}-", dir=o.TARGET))
    print(folder, flush=True)
    save(folder / "freeze.json", freeze)
    with ProcessPoolExecutor(max_workers=4) as pool:
        keys = list(pool.map(partial(simulate, folder=folder), items))
    assert keys == [x["id"] for x in items] and config(items) == freeze
    save(folder / "passed.json", dict(items=keys, requests=0))
    print("offline passed", len(keys), flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("size", type=int, choices=(18, 54))
    main(parser.parse_args().size)
