"""B2-7 only. No trial selector, input paths or formal task reader."""

import json
from pathlib import Path
import secrets
import subprocess
import sys
import time
import uuid

from host import Trial
from fixtures import FILES, EXE, materialize, digest, save
from oracle import validate
from evidence import packed
from transport import strict_json
from terra_b2 import Server, executable, CONFIG, BASE, MODEL, EFFORT

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
HELP = {
    "G1": "用 csv.DictReader 读取工作目录的 orders.csv (UTF-8)，列 id、note。",
    "G4": "用 sqlite3 读取工作目录 orders.sqlite 的 orders 表，列 id、note。",
    "G6": "用 import asheet 和 with asheet.open('orders') as b，通过 b.get(key, ['note'])['note'] 读取。",
}
TASK = """独立连通性检查。只读。首轮仅返回 {"tool":"python","code":"完整 Python 源码"}，在隔离工作目录查询字符串主键 91000002 的 note，只 print 该字符串。收到工具返回后仅返回 {"tool":"final","answer":{"status":"done","note":"实际读取的字符串"}}。每轮一个 JSON 对象。不得修改数据或调用其他工具。"""


def initial(g):
    return [dict(task=TASK, tools=HELP[g])]


def frozen():
    base = HERE / "b2-6-validation.json"
    proof = json.loads(base.read_bytes())
    assert digest(EXE) == proof["environment"]["release"]
    for f, h in proof["sources"].items():
        assert digest(ROOT / f) == h, f
    cli = executable()
    return dict(
        stage="B2-7",
        formal_trials=0,
        formal_authorized=False,
        model=MODEL,
        effort=EFFORT,
        baseline=digest(base),
        constraints=proof["config"],
        release=digest(EXE),
        cli=digest(cli),
        version=subprocess.check_output([cli, "--version"], text=True).strip(),
        config=CONFIG,
        base_instructions=BASE,
        driver=digest(Path(__file__)),
        transport=digest(HERE / "terra_b2.py"),
    )


def play(t):
    messages = initial(t.group)
    for tool in ("python", "final"):
        assert t.calls < 20 and t.usage["input"] < 250000 and t.usage["output"] < 8000
        t.remaining()
        prompt = packed(messages)
        meta = {}
        start = time.monotonic_ns()
        try:
            with Server(t.deadline) as server:
                meta["settings"] = server.start()
                text, usage = server.generate(prompt, meta)
                wait = time.monotonic_ns() - start
                action = strict_json(text)
                assert action["tool"] == tool and set(action) == {
                    "tool",
                    "code" if tool == "python" else "answer",
                }
                t.log.emit(
                    "model",
                    "provider",
                    ordinal=t.turn + 1,
                    record=t.log.blob(packed(meta)),
                    wait_ns=wait,
                )
                result = t.act(
                    action,
                    usage=usage,
                    prompt=prompt,
                    reply=text.encode(),
                    wait_ns=wait,
                )
        except Exception as exc:
            t.log.emit(
                "model",
                "provider_failure",
                record=t.log.blob(packed(meta)),
                prompt=t.log.blob(prompt),
                error=type(exc).__name__,
                elapsed_ns=time.monotonic_ns() - start,
            )
            raise
        messages.extend([action, dict(result=result)])


def run():
    folder = ROOT / "target" / ("B2-7-" + uuid.uuid4().hex[:12])
    folder.mkdir()
    print(folder, flush=True)
    save(folder / "freeze.json", frozen())
    for g in HELP:
        rows = [
            [
                str(91000000 + i),
                "link",
                "east",
                "a",
                "b",
                i,
                100,
                0,
                False,
                secrets.token_hex(8),
            ]
            for i in (1, 2, 3)
        ]
        src = folder / ("synthetic-" + g)
        materialize(src, rows)
        assert validate(src, g, rows, 1)
        print(g, flush=True)
        with Trial(folder / g, "link-" + g, "connectivity", g, src / FILES[g]) as t:
            play(t)
            assert t.rev == 1 and not t.spent
            state = validate(t.home, g, rows, 1)
            t.log.emit("tool", "checked", logical=state, revision=t.rev)
        assert not t.home.exists()
        print(g, t.turn, t.usage, flush=True)


if __name__ == "__main__":
    if sys.argv[1:] != ["--live-link-only"]:
        raise SystemExit("B2-7 requires --live-link-only")
    run()
