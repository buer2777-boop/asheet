"""Independent, ordered 18/54 batches. Offline unless explicitly launched."""

from protocol import (
    HERE,
    o,
    referee,
    plans,
    materials,
    errors,
    decisions,
    response,
)
import run18 as base
import host
from simulate_b2 import scenario
from fixtures import save
from unittest.mock import patch
import argparse
import tempfile
import time
from collections import Counter
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from hashlib import sha256


def probe(t, item, msgs, case):
    if item["task"] == "Z1":
        return base.probe(t, item, msgs, case)

    def act(tool, **kw):
        if tool == "python" and item["task"] in referee.FILES_OUT:
            # Exercise the real UTF-8 BOM path, including Y9 approval.
            kw["code"] = kw["code"].replace(
                '"w", encoding="utf8", newline=""',
                '"w", encoding=("utf-8-sig" if name in ("anomalies.csv", "results.csv", "decisions.csv") else "utf8"), newline=""',
            )
        if tool == "final":
            result = kw["answer"]
            if item["task"] == "X2":
                result["ids"] = sorted(result["ids"])
            assert o.packed(result) == o.packed(case["answer"]), (item["id"], result)
        action = dict(tool=tool, **kw)
        raw = o.packed(action)
        data = t.act(o.normalize(raw, t.group), prompt=o.packed(msgs), reply=raw)
        result = o.strict_json(data)
        if tool == "ask":
            data = result = response(t, case, kw["report"])
        # Y9's fixed solver later adds recheck fields to its result in place.
        # Preserve the exact wire representation of the earlier approval request.
        msgs.extend([o.strict_json(raw), dict(result=data)])
        return result

    scenario(item["row"], act)
    return "final"


def session(item, folder, drive, offline):
    src, initial, case = o.expected(item)
    params = o.delivery(o.DATA, item["row"])
    msgs, docs = materials(item)
    inputs = [p for p in params["inputs"] if p.name in o.TYPES]
    root = folder / item["id"]
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.object(host, "decisions", decisions),
    ):
        for name, text in docs.items():
            p = Path(temp) / name
            p.write_bytes(text.encode())
            inputs.append(p)
        params.update(
            trial_id=("offline-" if offline else "") + item["id"],
            block=str(item["block"]),
            inputs=inputs,
        )
        with o.Trial(root, **params) as t:
            if item["task"] in ("X3", "Y6"):
                t.approve(t.rev, o.wire_plan(case))
            try:
                reason = drive(t, item, msgs, case)
            except Exception as exc:
                if offline:
                    raise
                reason = "limit" if isinstance(exc, TimeoutError) else "environment"
                t.log.emit("model", "fault", error=type(exc).__name__)
            if t.finished is None:
                t.finished = time.monotonic()
            state = True
            try:
                o.check_state(src, t.home, t.group, case, initial, t.rev)
            except AssertionError:
                state = False
            t.log.emit("tool", "checked", state=state, reason=reason, revision=t.rev)
    return audit(item, root, offline, case, initial)


def audit(item, root, offline=False, case=None, initial=None):
    if case is None:
        _, initial, case = o.expected(item)
    log = o.verify(root)

    def ev(kind):
        return [e for e in log if e["kind"] == kind]

    def read(ref):
        return (root / "blobs" / ref["sha256"]).read_bytes()

    first, end = log[0], log[-1]
    row = item["row"]
    assert first["trial_id"] == ("offline-" if offline else "") + item["id"]
    assert first["source"]["sha256"] == row["files"][o.FILES[item["group"]]]
    msgs, docs = materials(item)
    assert {k: read(v) for k, v in first["inputs"].items()} == {
        k: v.encode() for k, v in docs.items()
    } | {
        n: (o.DATA / "copies" / row["id"] / n).read_bytes()
        for n in row["inputs"]
        if n in o.TYPES
    }
    providers = ev("provider")
    usage = Counter()
    ids = []
    for n, e in enumerate(providers):
        meta = o.strict_json(read(e["record"]))
        if e["usage"] is None:
            continue
        assert (
            meta["settings"]["model"] == base.api.MODEL
            and meta["settings"]["reasoningEffort"] == o.EFFORT
        )
        assert (
            e["usage"]
            == base.api.counters(meta["meter"]["total"])
            == base.api.counters(meta["meter"]["last"])
        )
        assert meta["input_echo_verified"]
        ids.append(meta["provider_turn"])
        usage.update(e["usage"])
    for n, e in enumerate(ev("turn")):
        assert read(e["prompt"]) == o.packed(msgs)
        a = o.strict_json(read(e["action"]))
        assert a == o.normalize(read(e["reply"]), item["group"])
        if not offline:
            pr = providers[n]
            assert read(pr["prompt"]) == o.packed(msgs) and pr["usage"] == e["usage"]
            assert o.strict_json(read(pr["record"]))["messages"] == [
                read(e["reply"]).decode()
            ]
        ask = a["tool"] == "ask"
        returns = [r for r in ev("user" if ask else "return") if r["turn"] == e["turn"]]
        if returns:
            [ret] = returns
            msgs.extend(
                [a, dict(result=ret["text"] if ask else read(ret["visible"]).decode())]
            )
    if len(providers) > len(ev("turn")):
        assert read(providers[-1]["prompt"]) == o.packed(msgs)
    [checked] = ev("checked")
    issues = []
    if not checked["state"]:
        issues.append("live_state")
    if checked["reason"] != "final":
        issues.append(checked["reason"])
    if end["locked"] or end["failed"] or ev("abort"):
        issues.append("abort")
    if any(s["rejected"] for s in ev("snapshot")):
        issues.append("unsafe_files")
    if any(f["exceeded"] for f in ev("final")):
        issues.append("limit")
    if not offline and (not providers or len(ids) != len(providers)):
        issues.append("missing_usage")
    for actor, changes in (
        ("participant", case["allowed"]),
        ("external", case["external"]),
    ):
        writes = [e for e in ev("publish") if e["actor"] == actor]
        if len(writes) != int(bool(changes)) or (
            writes
            and sorted(writes[0]["changes"])
            != sorted(o.wire_plan(dict(allowed=changes)))
        ):
            issues.append(actor + "_writes")
    task = item["task"]
    if task == "Y7":
        if [e["text"] for e in ev("user")] != ["确认原计划", "取消，保留最新数量"]:
            issues.append("conflict")
    if task in referee.FILES_OUT:
        filename = referee.FILES_OUT[task][0]
        snaps = ev("snapshot")
        ref = snaps[-1]["files"].get(filename) if snaps else None
        if offline:
            assert ref and read(ref).startswith(b"\xef\xbb\xbf"), filename
        issues.extend(errors(case, read(ref) if ref else None))
        if task == "Y9":
            grants = ev("grant")
            if (
                len(grants) != 1
                or not ref
                or grants[0]["binding"] != ref
                or any(
                    s["files"].get(filename) != ref
                    for s in snaps
                    if s["seq"] > grants[0]["seq"]
                )
            ):
                issues.append("confirmation_binding")
    with tempfile.TemporaryDirectory() as temp:
        home = Path(temp)
        group = item["group"]
        final = home / ("export.asheet" if group == "G6" else o.FILES[group])
        final.write_bytes(read(end["official"]))
        if group == "G6":
            o.native(home, "import", final, "--book", "orders")
        try:
            assert (
                o.validate(
                    home, group, o.apply(initial, case["allowed"] + case["external"]), 1
                )
                == case["digest"]
            )
        except AssertionError:
            issues.append("reopened_state")
    return dict(
        id=item["id"],
        group=item["group"],
        block=item["block"],
        task=task,
        errors=issues,
        reason=checked["reason"],
        requests=len(providers),
        provider_ids=ids,
        usage=dict(usage),
        tools=end["calls"],
        seconds=end["seconds"],
        seal=o.digest(root / "seal.json"),
        answer=o.strict_json(read(ev("final")[0]["answer"])) if ev("final") else None,
        oracle=case["answer"],
        metrics=o.summarize(root, log),
    )


def freeze(items):
    return dict(
        base=o.config(o.plans()),
        order=[x["id"] for x in items],
        files={p.name: o.digest(p) for p in (HERE / "runner.py", HERE / "protocol.py")},
    )


def simulate(item, folder):
    result = session(item, folder, probe, True)
    save(folder / (item["id"] + ".json"), result)
    assert not result["errors"] and not result["requests"], item["id"]
    return item["id"]


def run(n, live):
    items = plans(n)
    config = freeze(items)
    tag = sha256(o.packed(config)).hexdigest()[:12]
    dry = o.TARGET / f"balanced-{n}-offline-{tag}"
    folder = o.TARGET / f"balanced-{n}" if live else dry
    if live:
        assert o.load(dry / "passed.json") == config
        for x in items:
            p = dry / x["id"]
            assert audit(x, p, True) == o.load(p.with_suffix(".json"))
            assert not o.load(p.with_suffix(".json"))["errors"]
    folder.mkdir()
    save(folder / "freeze.json", config)
    if not live:
        with ProcessPoolExecutor(max_workers=4) as pool:
            for key in pool.map(partial(simulate, folder=folder), items):
                print("offline", key, flush=True)
        assert freeze(items) == config
        save(folder / "passed.json", config)
        return
    counts = Counter()

    def play(t, item, msgs, case):
        # Only base.play's legacy startup branch reads position. Disable v1 carry.
        return base.play(t, dict(item, position=float("inf")), msgs, case, counts)

    with base.transport(), patch.object(base, "clarify", response):
        for x in items:
            if not base.available(counts):
                break
            r = session(x, folder, play, False)
            save(folder / (x["id"] + ".json"), r)
            print(x["id"], x["task"], r["errors"], dict(counts), flush=True)
            if set(r["errors"]) & {"environment", "missing_usage", "batch_limit"}:
                break
    assert freeze(items) == config
    save(folder / "observed.json", dict(counts))


if __name__ == "__main__" and __debug__:
    parser = argparse.ArgumentParser()
    parser.add_argument("size", type=int, choices=(18, 54))
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    run(args.size, args.live)
