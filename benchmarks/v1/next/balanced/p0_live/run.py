"""P0, 18 live trials only. Refuse to overwrite, resume or reuse any response."""

import sys
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import offline_p0 as p
from runner import HERE, base, o, plans, response, save

OLD = o.TARGET / "balanced-18"
ROOT = o.TARGET / "p0-formal"
RUN = ROOT / "balanced-18"


@contextmanager
def runtime():
    with (
        patch.object(p.runner, "materials", p.p0.materials),
        patch.object(p.engine, "OPS", p.engine.OPS | {"distinct", "profile"}),
        patch.object(p.engine, "EXE", p.EXE),
        patch.object(p.host, "EXE", p.EXE),
        patch.object(p.fixtures, "EXE", p.EXE),
    ):
        yield


def freeze(items, dry):
    config = p.config(items)
    assert config == o.load(dry / "freeze.json")
    previous = o.load(OLD / "freeze.json")
    old = previous["base"]
    order = [x["id"] for x in items]
    assert len(order) == 18 and order == previous["order"]
    assert o.load(dry / "passed.json") == dict(items=order, requests=0)
    assert old["source"] == config["manifest"]
    assert old["cli"] == o.digest(base.api.executable())
    assert old["model"] == base.api.MODEL and old["effort"] == base.EFFORT
    assert old["limits"] == base.CAP
    for folder, refs in [(HERE, previous["files"]), (HERE.parent, old["files"])]:
        for name, digest in refs.items():
            assert o.digest(folder / name) == digest
    for n, digest in old["plans"].items():
        assert o.digest(HERE.parent / f"plan-{n}.csv") == digest
    proof = o.load(HERE.parents[1] / "b2/b2-6-validation.json")
    changed = {k for k, h in proof["sources"].items() if o.digest(p.ROOT / k) != h}
    assert changed == {"python/asheet/_book.py"}
    assert o.digest(p.ROOT / "target/release/asheet.exe") == old["release"]
    return dict(
        mode="p0-live",
        order=order,
        model=old["model"],
        effort=old["effort"],
        cli=old["cli"],
        limits=old["limits"],
        plans=old["plans"],
        baseline=o.digest(OLD / "freeze.json"),
        preflight=dry.name,
        offline=config,
        driver=o.digest(Path(__file__)),
    )


def main(dry):
    if RUN.exists():
        raise FileExistsError(RUN)
    items = plans(18)
    cfg = freeze(items, dry)
    counts = Counter()

    def play(t, item, msgs, case):
        return base.play(t, dict(item, position=float("inf")), msgs, case, counts)

    with runtime():
        for item in items:
            path = dry / item["id"]
            proof = p.runner.audit(item, path, True)
            assert proof == o.load(path.with_suffix(".json"))
            assert not proof["errors"] and not proof["requests"]
        assert cfg == freeze(items, dry)
        RUN.mkdir(parents=True)
        save(RUN / "freeze.json", cfg)
        with base.transport(), patch.object(base, "clarify", response):
            for item in items:
                if not base.available(counts):
                    break
                print("start", item["id"], item["group"], item["task"], flush=True)
                r = p.runner.session(item, RUN, play, False)
                save(RUN / (item["id"] + ".json"), r)
                print("sealed", r["id"], r["errors"], dict(counts), flush=True)
                if set(r["errors"]) & {"environment", "missing_usage", "batch_limit"}:
                    break
        assert cfg == freeze(items, dry)
        save(RUN / "observed.json", dict(counts))


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3 or sys.argv[1] != "--live-18":
        raise SystemExit("Expected --live-18 and P0 offline directory name")
    main(o.TARGET / sys.argv[2])
