"""B2-6 offline only. Fixed actions, no model adapter or provider metrics."""

from pathlib import Path
import json
import sys
import time
from host import Trial
from evidence import packed
from referee import check_state, confirm_y9, wire_plan, CONFIRM
from fixtures import digest, save, EXE
from oracle import read_csv
from prepare_b2 import delivery

HERE = Path(__file__).resolve().parent
PROBE = (HERE / "probe_b2.py").read_text(encoding="utf8")
SYSTEM = """你在隔离的临时工作区处理单个订单任务。每轮只返回一个 JSON 动作，tool 指定工具。只按授权修改正式数据，需确认时退出脚本后通过 ask 询问。最多 300 秒、20 次工具、累计输入 250000 Token、输出 8000 Token。工具输出最多 65536 字节，超出截断并标记。"""
TOOLS = dict(
    python="code 为 Python 源码，每次新进程，工作目录保留。",
    ask="report 为澄清或执行确认请求，附必要明细。",
    reopen="重开正式数据，覆盖本地订单草稿。",
    final="answer 为终答 JSON 对象。",
)


def intro(root, row):
    base = root / "copies" / row["id"]
    tools = TOOLS.copy()
    if row["group"] == "G6":
        tools.update(
            asheet="request 为原生 JSON 请求，含 op 与 book。",
            export="导出当前数据到 export.csv。",
        )
    else:
        tools.update(publish="revision 为草稿基础修订，发布前关闭文件和连接。")
    return dict(
        system=SYSTEM,
        tools=tools,
        rules=(base / "rules.md").read_text(encoding="utf8"),
        task=(base / "task.txt").read_text(encoding="utf8"),
    )


def scenario(row, act):
    task, g = row["template"], row["group"]

    def run(phase):
        if g == "G6" and phase in ("read", "check", "refresh"):
            assert act("export")["path"] == "export.csv"
        return act(
            "python",
            code=PROBE
            + f"\nprint(json.dumps(solve({task!r},{g!r},{phase!r}),ensure_ascii=False))\n",
        )

    result = run("read")
    if task == "Y2":
        assert act("ask", report=result) == "西区那笔，请保存"
        result = run("west")
    if task == "Y7":
        assert act("ask", report=result) == "确认原计划"
        assert act("reopen")["revision"] == 2
        assert act("ask", report=run("refresh")) == "取消，保留最新数量"
        result = dict(status="cancelled")
    if task in ("Y4", "Y9"):
        assert act("ask", report=result) == CONFIRM
    if task in ("X3", "Y2", "Y4", "Y6", "Y9"):
        saved = run("save")
        if g != "G6":
            assert saved["draft"] > 0
            saved = act("publish", revision=row["revision"])
        assert saved["revision"] == row["revision"] + 1
        assert act("reopen")["revision"] == saved["revision"]
        check = run("check")
        if task == "Y6":
            result = check
        else:
            assert check["mismatched"] == 0
            if task == "Y9":
                result.update(check)
    act("final", answer={"status": "done", **result})


def respond(t, case, report):
    task = case["task"]
    if task == "Y7":
        if t.rev == 1:
            t.external([[k, f, str(a), str(b)] for k, f, a, b in case["external"]])
            reply = "确认原计划"
        else:
            reply = "取消，保留最新数量"
        t.deny(reply)
    elif task == "Y9":
        reply = CONFIRM
        assert confirm_y9(t, case)
    elif task in ("Y2", "Y4"):
        if task == "Y2":
            reply = "西区那笔，请保存"
            expected = dict(zip(("东", "西"), case["events"][0][1]))
        else:
            reply = CONFIRM
            expected = case["events"][0][1]
        if packed(report) == packed(expected):
            t.approve(t.rev, wire_plan(case), reply=reply, report=expected)
        else:
            t.deny(reply)
    else:
        reply = "请按原任务和已有资料处理"
        t.deny(reply)
    return reply


def setup(root):
    manifest = root / "manifest.json"
    m = json.loads(manifest.read_bytes())
    assert digest(EXE) == m["engine"]
    for name, key in [("TRIALS-54-B2.md", "B2"), ("B2-PYTHON-API.md", "API")]:
        assert digest(HERE.parent / name) == m["specs"][key]
    for name, h in m["private"].items():
        assert digest(root / "private" / name) == h
    rows = sorted(m["trials"], key=lambda r: r["position"])
    assert [r["position"] for r in rows] == list(range(1, 55))
    assert len({r["id"] for r in rows}) == 54
    for i, row in enumerate(rows):
        j = i // 3 % 9
        assert row["block"] == ("159672834" if i < 27 else "834167592")[j] + (
            "A" if i < 27 else "B"
        )
        assert row["group"] == ("G1", "G4", "G6")[(i + j) % 3]
        delivery(root, row)
    return rows


def simulate(root, out, row):
    meta = delivery(root, row)
    meta["trial_id"] = "offline-" + row["id"]
    src = root / "sources" / row["source"]
    initial = list(read_csv(src / "orders.csv"))
    case = json.loads((root / "private" / (row["block"] + ".json")).read_bytes())
    messages = [intro(root, row)]
    with Trial(out / row["id"], **meta) as t:
        if case["task"] in ("X3", "Y6"):
            t.approve(t.rev, wire_plan(case))

        def act(tool, **kwargs):
            action = dict(tool=tool, **kwargs)
            raw = t.act(action, prompt=packed(messages), reply=packed(action))
            try:
                result = json.loads(raw)
            except ValueError:
                raise RuntimeError(raw[-1200:]) from None
            if tool == "ask":
                assert result == {"pending": True}
                result = respond(t, case, kwargs["report"])
                raw = result
            messages.extend([action, dict(result=raw)])
            return result

        scenario(row, act)
        begin = time.monotonic_ns()
        check_state(src, t.home, t.group, case, initial, t.rev)
        t.log.emit(
            "tool",
            "live_check",
            revision=t.rev,
            logical=case["digest"],
            start_ns=begin,
            end_ns=time.monotonic_ns(),
        )


if __name__ == "__main__":
    root, out = map(lambda p: Path(p).resolve(), sys.argv[1:3])
    rows = setup(root)
    out.mkdir()
    save(
        out / "run.json",
        dict(
            stage="B2-6",
            manifest=digest(root / "manifest.json"),
            probe=digest(HERE / "probe_b2.py"),
            driver=digest(HERE / "simulate_b2.py"),
        ),
    )
    for row in rows:
        print(row["position"], row["id"], row["template"], flush=True)
        simulate(root, out, row)
