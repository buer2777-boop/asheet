"""Read-only B2-7 replay. No provider process or participant program executed."""

import json
from pathlib import Path
import sys
import tempfile
from integration_b2 import initial, HELP, MODEL, EFFORT, HERE
from terra_b2 import counters, BASE, CONFIG
from audit import summarize
from evidence import packed, verify, regular
from fixtures import FILES, EXE, digest, native
from oracle import validate, read_csv
from transport import strict_json


def check_group(folder, g, seen):
    archive = folder / g
    log = verify(archive)

    def events(kind):
        return [e for e in log if e["kind"] == kind]

    def read(ref):
        return regular(archive / "blobs" / ref["sha256"]).read_bytes()

    start, stop = log[0], log[-1]
    assert all(
        (e["trial_id"], e["block"], e["group"]) == ("link-" + g, "connectivity", g)
        for e in log
    )
    assert (
        not stop["failed"]
        and not stop["locked"]
        and stop["seconds"] <= 300
        and stop["revision"] == 1
    )
    assert not any(
        events(k)
        for k in (
            "provider_failure",
            "abort",
            "attempt",
            "grant",
            "publish",
            "user",
            "budget",
            "rejected",
        )
    )
    src = folder / ("synthetic-" + g)
    assert start["source"]["sha256"] == digest(src / FILES[g])
    rows = list(read_csv(src / "orders.csv"))
    assert [r[0] for r in rows] == ["91000001", "91000002", "91000003"]
    expected = rows[1][-1]
    [live] = events("checked")
    assert validate(src, g, rows, 1) == live["logical"]
    with tempfile.TemporaryDirectory() as d:
        home = Path(d)
        path = home / ("final.asheet" if g == "G6" else FILES[g])
        path.write_bytes(read(stop["official"]))
        if g == "G6":
            native(home, "import", path, "--book", "orders")
        assert validate(home, g, rows, 1) == live["logical"]
    metrics = summarize(archive, log)
    [call] = events("call")
    [script] = events("script")
    [ret] = events("return")
    [snapshot] = events("snapshot")
    [final] = events("final")
    assert (
        call["tool"] == "python"
        and not snapshot["rejected"]
        and not ret["exit_code"]
        and not script["exit_code"]
    )
    assert snapshot["files"] == ({} if g == "G6" else {FILES[g]: start["source"]})
    assert script["raw"] == ret["raw"] == ret["visible"]
    result = read(ret["visible"]).decode()
    assert result.strip() == expected
    answer = dict(status="done", note=expected)
    assert read(final["answer"]) == packed(answer)
    assert final["seq"] < live["seq"] and not final["exceeded"]
    messages = initial(g)
    assert expected not in packed(messages).decode()
    usages = []
    for n, (event, turn) in enumerate(
        zip(events("provider"), events("turn"), strict=True), 1
    ):
        assert event["ordinal"] == turn["turn"] == n and event["seq"] + 1 == turn["seq"]
        assert event["wait_ns"] == turn["wait_ns"] > 0
        assert read(turn["prompt"]) == packed(messages)
        record = strict_json(read(event["record"]))
        assert record["settings"] == dict(
            model=MODEL,
            modelProvider="openai",
            reasoningEffort=EFFORT,
            approvalPolicy="never",
        )
        assert (
            record["input_echo_verified"]
            and not record["unexpected"]
            and record["status"] == "completed"
        )
        for k in ("thread", "provider_turn"):
            value = record[k]
            assert value and value not in seen
            seen.add(value)
        [text] = record["messages"]
        assert text.encode() == read(turn["reply"])
        action = strict_json(text)
        assert packed(action) == read(turn["action"])
        meter = record["meter"]
        usage = counters(meter["last"])
        assert (
            usage == counters(meter["total"]) == turn["usage"]
            and turn["usage_complete"]
        )
        usages.append(usage)
        if n == 1:
            assert action == dict(tool="python", code=read(script["source"]).decode())
            assert turn["seq"] < call["seq"] < script["seq"] < ret["seq"]
            messages.extend([action, dict(result=result)])
        else:
            assert ret["seq"] < event["seq"] < final["seq"]
            assert action == dict(tool="final", answer=answer)
    assert len(usages) == stop["turns"] == 2
    assert metrics["model"]["usage"] == {
        k: sum(u[k] for u in usages) for k in usages[0]
    }
    assert final["usage"] == {
        k: metrics["model"]["usage"][k] for k in ("input", "output")
    }
    if g == "G6":
        assert any(
            e["op"] == "read" and e["actor"] == "script" and e["call"] == 1
            for e in events("request")
        )
        assert all(e["op"] in ("describe", "head", "read") for e in events("request"))
    else:
        assert not events("request")
    return dict(
        seal=digest(archive / "seal.json"),
        turn_usage=usages,
        seconds=stop["seconds"],
        initialization_ns=start["initialization_ns"],
        metrics=metrics,
    )


def replay(folder):
    cfg = strict_json((folder / "freeze.json").read_bytes())
    assert (
        cfg["stage"] == "B2-7"
        and cfg["formal_trials"] == 0
        and not cfg["formal_authorized"]
    )
    assert cfg["release"] == digest(EXE) and cfg["baseline"] == digest(
        HERE / "b2-6-validation.json"
    )
    assert cfg["driver"] == digest(HERE / "integration_b2.py") and cfg[
        "transport"
    ] == digest(HERE / "terra_b2.py")
    assert cfg["config"] == CONFIG and cfg["base_instructions"] == BASE
    seen = set()
    groups = {g: check_group(folder, g, seen) for g in HELP}
    total = {
        k: sum(v["metrics"]["model"]["usage"][k] for v in groups.values())
        for k in ("input", "cached", "output", "reasoning")
    }
    return dict(
        stage="B2-7",
        archive=folder.name,
        freeze=cfg,
        formal_trials=0,
        link_turns=6,
        usage=total,
        groups=groups,
    )


if __name__ == "__main__":
    print(json.dumps(replay(Path(sys.argv[1]).resolve()), indent=2, ensure_ascii=False))
