"""B2-8. One exclusive archive per formal trial. No arbitrary trial selection."""

import sys
import time
from simulate_b2 import (
    intro,
    setup,
    delivery,
    respond,
    wire_plan,
    check_state,
    Trial,
    HERE,
)
from integration_b2 import ROOT, frozen
from terra_b2 import Server, counters
from evidence import packed, verify, digest as sha
from transport import strict_json
from fixtures import digest, save
from oracle import read_csv
from audit import summarize, tokenizer
from adjudicate_b2 import inspect_archive
from validate_link_b2 import check as check_link

TARGET = ROOT / "target"
DATA = TARGET / "B2-6-input"
OUT = TARGET / "B2-8-formal"
PROTOCOL = """动作参数直接放在顶层，如 {"tool":"python","code":"..."}、{"tool":"ask","report":{...}}、{"tool":"final","answer":{...}}。result 是上一动作的可见返回。程序用 print 输出，文件跨调用保留。正式写入后需复查时，reopen 将工作区订单刷新为正式状态，再独立读回。ask 提交澄清或确认，report 只含所需字段，澄清候选用地区名映射到订单号，数量报价用 before、after、delta，批量预览用 count、delta、total，接受/拒绝类预览用 accepted_count、rejected_count、delta、total。核对匹配数时请打印仅含 matched、mismatched、total 的 JSON。
终答 answer 只含 status 和要求的字段。单笔查询用 id、quantity、price、revenue，筛选用 ids、count、total，收入前后与全表变化用 before、after、delta，单独影响用 delta，明细用 rows（订单号到收入的映射），批量结果沿用预览字段。需要解释时用 reason，取消只报 status，拒绝另含 reason。附件题按给定终答字段。变化用新减旧，正数无加号。"""
OTHER = "请按原任务和已有资料处理"


def load(p):
    return strict_json(p.read_bytes())


def prompt(row):
    first = intro(DATA, row)
    first["system"] += "\n" + PROTOCOL
    return [first]


def case_for(row):
    return load(DATA / "private" / (row["block"] + ".json"))


def answer_user(t, case, report, number):
    task = case["task"]
    if number > (2 if task == "Y7" else 1) or task not in ("Y2", "Y4", "Y7", "Y9"):
        t.deny(OTHER)
        return OTHER
    if task == "Y2" and packed(report) != packed(
        dict(zip(("东", "西"), case["events"][0][1]))
    ):
        t.deny(OTHER)
        return OTHER
    if task in ("Y4", "Y9") and (t.spent or t.rev != 1):
        t.deny(OTHER)
        return OTHER
    return respond(t, case, report)


def decode(text, g):
    a = strict_json(text)
    if not isinstance(a, dict) or not isinstance(a.get("tool"), str):
        raise ValueError()
    tool = a["tool"]
    args = {"python": "code", "ask": "report", "final": "answer", "reopen": None}
    if g == "G6":
        args.update(asheet="request", export=None)
    else:
        args.update(publish="revision")
    if tool not in args or set(a) != ({"tool", args[tool]} if args[tool] else {"tool"}):
        raise ValueError()
    if tool == "asheet" and not isinstance(a["request"], dict):
        raise ValueError()
    packed(a)
    return a


def play(t, row, case, server=Server):
    messages = prompt(row)
    asks = 0
    if case["task"] in ("X3", "Y6"):
        t.approve(t.rev, wire_plan(case))
    while not t.answered:
        if t.calls >= 20 or t.usage["input"] >= 250000 or t.usage["output"] >= 8000:
            raise TimeoutError()
        t.remaining()
        data = packed(messages)
        meta = {}
        begin = time.monotonic_ns()
        with server(t.deadline) as s:
            try:
                meta["settings"] = s.start()
                text, usage = s.generate(data, meta)
                assert meta["input_echo_verified"] and usage == counters(
                    meta["meter"]["total"]
                )
            finally:
                wait = time.monotonic_ns() - begin
                t.log.emit(
                    "model",
                    "provider",
                    ordinal=t.turn + 1,
                    record=t.log.blob(packed(meta)),
                    input_ref=t.log.blob(data),
                    wait_ns=wait,
                )
            try:
                action = decode(text, t.group)
            except (ValueError, TypeError, OverflowError, RecursionError):
                return "invalid_action"
            result = t.act(
                action, usage=usage, prompt=data, reply=text.encode(), wait_ns=wait
            )
        if action["tool"] == "ask":
            asks += 1
            result = answer_user(t, case, action["report"], asks)
        messages.extend([action, dict(result=result)])
        if t.locked:
            return "uncertain"
    if t.usage["input"] > 250000 or t.usage["output"] > 8000:
        return "budget"
    return "final"


def execute(row):
    case = case_for(row)
    src = DATA / "sources" / row["source"]
    initial = list(read_csv(src / "orders.csv"))
    path = OUT / row["id"]
    with Trial(path, **delivery(DATA, row)) as t:
        try:
            reason = play(t, row, case)
        except TimeoutError:
            reason = "budget"
        except Exception as exc:
            reason = "environment"
            t.log.emit(
                "tool",
                "fault",
                error=type(exc).__name__,
                location=exc.__traceback__.tb_lineno,
            )
        if t.finished is None:
            t.finished = time.monotonic()
        live = True
        try:
            check_state(src, t.home, t.group, case, initial, t.rev)
        except AssertionError:
            live = False
        except Exception:
            live = False
            reason = "environment"
        t.log.emit("tool", "admission", reason=reason, live=live, revision=t.rev)
    assert not t.home.exists()
    log = verify(path)
    metrics = summarize(path, log)
    save(path / "metrics.json", metrics)
    verdict = inspect_archive(DATA, path, dict(live_history_verified=live))
    save(path / "initial-judge.json", verdict)
    return dict(
        id=row["id"],
        position=row["position"],
        reason=reason,
        seal=digest(path / "seal.json"),
        calls=t.calls,
        turns=t.turn,
        usage=metrics["model"]["usage"],
        seconds=log[-1]["seconds"],
    )


def checks(rows):
    dry = TARGET / "B2-8-driver-check-v2"
    assert load(dry / "passed") == {"count": 4}
    controls = {}
    for suffix in ("10", "23", "40", "54"):
        path = dry / ("B54-B2-" + suffix)
        log = verify(path)
        assert not log[-1]["failed"] and log[-1]["trial_id"].startswith("offline-")
        controls[suffix] = digest(path / "seal.json")
    b6 = load(HERE / "b2-6-validation.json")
    b7 = load(HERE / "b2-7-validation.json")
    latest = load(TARGET / "B2-8-prereqs.json")
    for k, v in b6.items():
        if k != "sources":
            assert latest[k] == v, k
    assert frozen() == b7["freeze"]
    assert (
        check_link(TARGET / b7["archive"], TARGET / b7["initial_failure"]["archive"])
        == b7
    )
    assert digest(DATA / "manifest.json") == b6["manifest"]
    for r in rows:
        assert digest(DATA / "private" / (r["block"] + ".json")) == r["judge"]
        assert (
            load(TARGET / "B2-8-precheck" / "summary.json")["seals"][r["id"]]
            == b6["seals"][r["id"]]
        )
    with Server(time.monotonic() + 60) as server:
        settings = server.start()
    enc, _ = tokenizer()
    assert enc
    return dict(
        version="B2-8.1",
        driver_checks=controls,
        authorized_trials=54,
        manifest=b6["manifest"],
        specs=b6["specs"],
        environment=b6["environment"],
        settings=settings,
        transport={
            k: v
            for k, v in b7["freeze"].items()
            if k
            not in (
                "stage",
                "formal_trials",
                "formal_authorized",
                "driver",
                "constraints",
            )
        },
        limits=b6["config"] | {"provider_verified": True},
        sources={
            p.relative_to(ROOT).as_posix(): digest(p) for p in sorted(HERE.glob("*.py"))
        }
        | b6["sources"],
        preflight=digest(TARGET / "B2-8-prereqs.json"),
        link=digest(HERE / "b2-7-validation.json"),
        protocol=PROTOCOL,
        order=[
            dict(
                id=r["id"],
                position=r["position"],
                block=r["block"],
                group=r["group"],
                prompt=sha(packed(prompt(r))),
            )
            for r in rows
        ],
    )


def main(mode):
    rows = setup(DATA)
    freeze = checks(rows)
    if mode == "--freeze":
        OUT.mkdir()
        save(OUT / "freeze.json", freeze)
        print(digest(OUT / "freeze.json"))
        return
    assert mode == "--authorized-54" and freeze == load(OUT / "freeze.json")
    for row in rows:
        path = OUT / row["id"]
        done = OUT / (row["id"] + ".json")
        if done.exists():
            result = load(done)
            assert result["id"] == row["id"] and result["seal"] == digest(
                path / "seal.json"
            )
            verify(path)
            continue
        assert not path.exists(), "partial archive: never resubmit"
        for f, h in freeze["sources"].items():
            assert digest(ROOT / f) == h
        assert (
            sha(packed(prompt(row))) == freeze["order"][row["position"] - 1]["prompt"]
        )
        assert digest(DATA / "private" / (row["block"] + ".json")) == row["judge"]
        print("START", row["position"], row["id"], row["template"], flush=True)
        result = execute(row)
        save(done, result)
        print("SEALED", result, flush=True)
        if result["reason"] in ("environment", "uncertain"):
            raise RuntimeError("inspect environment before continuing")
    print("54 sealed", flush=True)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in (["--freeze"], ["--authorized-54"]):
        raise SystemExit("select freeze or authorized run")
    main(sys.argv[1])
