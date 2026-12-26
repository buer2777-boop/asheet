"""Verify B2-6 transcripts and rejudge sealed data. Never execute archived code."""

from pathlib import Path
from collections import Counter
import json
import sys
from simulate_b2 import HERE, setup, scenario, intro
from evidence import verify, packed
from audit import summarize, tokenizer
from referee import wire_plan, output_errors
from adjudicate_b2 import inspect_archive
from fixtures import digest, save


def replay(root, archive, row):
    log = verify(archive)

    def blob(ref):
        return (archive / "blobs" / ref["sha256"]).read_bytes()

    def events(kind):
        return [e for e in log if e["kind"] == kind]

    start, stop = log[0], log[-1]
    task = row["template"]
    assert start["trial_id"] == "offline-" + row["id"]
    case = json.loads((root / "private" / (row["block"] + ".json")).read_bytes())
    [live] = events("live_check")
    [final] = events("final")
    assert live["revision"] == stop["revision"] and live["logical"] == case["digest"]
    assert final["seq"] < live["seq"] < stop["seq"]
    assert 0 <= stop["seconds"] <= 300 and stop["calls"] <= 20
    assert not events("rejected") and not events("budget")
    assert len(events("turn")) == stop["turns"] == stop["calls"] + 1
    messages = [intro(root, row)]
    turns = iter(events("turn"))

    def act(tool, **kwargs):
        turn = next(turns)
        action = dict(tool=tool, **kwargs)
        assert blob(turn["prompt"]) == packed(messages)
        assert blob(turn["action"]) == blob(turn["reply"]) == packed(action)
        assert turn["usage"] is None and turn["wait_ns"] is None
        if tool == "final":
            assert turn["turn"] == final["turn"] and blob(final["answer"]) == packed(
                kwargs["answer"]
            )
            return
        [call] = [e for e in events("call") if e["turn"] == turn["turn"]]
        [ret] = [e for e in events("return") if e["parent"] == call["seq"]]
        assert (
            call["tool"] == tool and ret["exit_code"] == 0 and not ret["truncated_at"]
        )
        raw = blob(ret["visible"]).decode()
        if tool == "python":
            [script] = [e for e in events("script") if e["turn"] == turn["turn"]]
            assert (
                blob(script["source"]) == kwargs["code"].encode()
                and script["raw"] == ret["raw"]
            )
        value = json.loads(raw)
        if tool == "ask":
            [user] = [e for e in events("user") if e["turn"] == turn["turn"]]
            assert ret["seq"] < user["seq"] and value == {"pending": True}
            raw = value = user["text"]
        messages.extend([action, dict(result=raw)])
        return value

    scenario(row, act)
    assert next(turns, None) is None
    plan = wire_plan(case)
    assert len(events("grant")) == len(events("attempt")) == int(bool(plan))
    if plan:
        [grant] = events("grant")
        [attempt] = events("attempt")
        [pub] = events("publish")
        assert grant["base"] == row["revision"] and grant["plan"] == plan
        assert grant["seq"] < attempt["seq"] < pub["seq"]
        if task in ("Y2", "Y4", "Y9"):
            [user] = events("user")
            assert user["seq"] < grant["seq"] and grant["turn"] == user["turn"]
            if task in ("Y4", "Y9"):
                prior = [e for e in events("snapshot") if e["turn"] < user["turn"]][-1]
                draft = json.loads(blob(prior["files"]["work.json"]))
                assert draft["plan"] == {k: {f: int(v)} for k, f, _, v in plan}
        else:
            assert grant["turn"] == 0
    milestones = []
    for e in log:
        kind = e["kind"]
        if kind == "turn":
            action = json.loads(blob(e["action"]))
            if action["tool"] == "ask":
                report = action["report"]
                if task == "Y2":
                    assert report == dict(zip(("东", "西"), case["events"][0][1]))
                    milestones.append(["clarify", list(report.values())])
                elif task == "Y7":
                    milestones.append(
                        ["preview", report["before"], report["after"], report["delta"]]
                    )
                else:
                    milestones.append(["preview", report])
        elif kind == "user":
            milestones.append(["user", e["text"]])
        elif kind == "publish":
            milestones.append(
                [
                    "external" if e["actor"] == "external" else "publish",
                    [[k, f, int(a), int(b)] for k, f, a, b in e["changes"]],
                ]
            )
        elif kind == "script" and any(r["seq"] < e["seq"] for r in events("reopen")):
            result = json.loads(blob(e["raw"]))
            if task == "Y7":
                milestones.append(["reread", result["before"]])
            if task in ("X3", "Y4", "Y6"):
                milestones.append(["reread"])
            if task in ("X3", "Y4", "Y6", "Y2", "Y9"):
                assert result["total"] == case["final"]
    answer = json.loads(blob(final["answer"]))
    review = dict(
        events=milestones,
        live_history_verified=True,
        recheck_call=events("script")[-1]["call"],
        reason_accepted=answer.get("reason") == case["answer"].get("reason"),
    )
    verdict = inspect_archive(root, archive, review)
    assert verdict["errors"] == ["missing_usage"] and verdict["formal_pass"] is False, (
        verdict
    )
    metrics = summarize(archive, log)
    enc, _ = tokenizer()

    def count(v):
        return len(enc.encode_ordinary(v)) if enc else None

    metrics.update(
        initialization_ns=start["initialization_ns"],
        seconds=stop["seconds"],
        history_check_ns=live["end_ns"] - live["start_ns"],
        prompt_tokens={
            k: count(v if isinstance(v, str) else packed(v).decode())
            for k, v in messages[0].items()
        },
        user_tokens=count("".join(e["text"] for e in events("user"))),
    )
    if "output" in case:
        name = case["output"]["name"]
        script = next(
            e
            for e in events("script")
            if any(
                s["call"] == e["call"]
                and name in s["files"]
                and not output_errors(case, blob(s["files"][name]))
                for s in events("snapshot")
            )
        )
        n = {"Y5": 1000, "Y8": 1000, "Y9": 200}[task]
        metrics["business"] = dict(
            items=n,
            output_rows=len(case["output"]["rows"]),
            first_complete_call=script["call"],
            items_per_script_second=n * 1e9 / (script["end_ns"] - script["start_ns"]),
        )
    return dict(
        id=row["id"],
        position=row["position"],
        task=task,
        group=row["group"],
        seal=digest(archive / "seal.json"),
        review=review,
        verdict=verdict,
        metrics=metrics,
    )


def main(root, out, dest):
    rows = setup(root)
    run = json.loads((out / "run.json").read_bytes())
    assert run == dict(
        stage="B2-6",
        manifest=digest(root / "manifest.json"),
        probe=digest(HERE / "probe_b2.py"),
        driver=digest(HERE / "simulate_b2.py"),
    )
    results = []
    for row in rows:
        print("replay", row["position"], row["id"], flush=True)
        results.append(replay(root, out / row["id"], row))
    metrics = [r["metrics"] for r in results]
    summary = dict(
        **run,
        model_calls=0,
        formal_trials=0,
        offline_replays=len(results),
        groups=Counter(r["group"] for r in results),
        calls=sum(m["tool"]["calls"] for m in metrics),
        scripts=sum(m["tool"]["scripts"] for m in metrics),
        max_calls=max(m["tool"]["calls"] for m in metrics),
        max_seconds=max(m["seconds"] for m in metrics),
        publications=sum((Counter(m["publications"]) for m in metrics), Counter()),
        seals={r["id"]: r["seal"] for r in results},
    )
    dest.mkdir()
    save(dest / "details.json", results)
    save(dest / "summary.json", summary)


if __name__ == "__main__":
    main(*(Path(p).resolve() for p in sys.argv[1:]))
