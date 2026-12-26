"""Paired model pilot with an allowlisted read-only JSON broker."""

from common import SEED, sales, sheet, table, write, dump, money, cli
import time
import subprocess
import shutil
import tempfile
import sys
import json
import csv
import random
from pathlib import Path
from decimal import Decimal


def model(folder, msg, timeout):
    p = subprocess.run(
        [
            shutil.which("codex.cmd"),
            "exec",
            "--ephemeral",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "--json",
            "-s",
            "read-only",
            "-m",
            "gpt-6.1-terra",
            "-c",
            'model_reasoning_effort="high"',
            "-",
        ],
        cwd=folder,
        input=msg.encode(),
        capture_output=True,
        timeout=timeout,
    )
    response = dict(exit=p.returncode)
    for line in p.stdout.splitlines():
        ev = json.loads(line)
        if ev["type"] == "turn.completed":
            response["usage"] = ev["usage"]
        it = ev.get("item", {})
        if ev["type"] == "item.completed" and it["type"] == "agent_message":
            response["answer"] = it["text"]
        if ev["type"] == "turn.failed":
            response["error"] = ev["error"]["message"][:180]
    return response


def trial(group, seed, task):
    rows = list(sales(1000, seed))
    k, _, q, c = rows[random.Random(seed).randrange(1000)]
    prompt = '只输出一个 JSON 对象，禁止使用 shell 或其他工具。你通过回复 JSON 来调用表格服务，下一轮收到历史记录。可选操作 {"op":"read","key":"主键"} 查销量、单价和收入，{"op":"preview","key":"主键","quantity":整数} 试算新销量并返回收入变化，{"answer":"金额"} 结束。金额两位小数，收入=销量乘单价。'
    if task == "lookup":
        prompt += f"查询订单 {k} 的收入。"
        expected = money(q * c)
    elif task == "impact":
        prompt += f"订单 {k} 销量改为100时总收入变化多少？按新值减原值。"
        expected = money((100 - q) * c)
    else:
        prompt += f"订单 {k} 和 {rows[0][0]} 的收入合计多少？"
        expected = money(q * c + rows[0][2] * rows[0][3])
    log = []
    r = dict(
        group=group,
        seed=seed,
        task=task,
        model="gpt-6.1-terra",
        effort="high",
        prompt=prompt,
        expected=expected,
        turns=log,
        passed=False,
    )
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        file = folder / "data.asheet"
        file.write_bytes(sheet(rows).encode())
        data = folder / "data.csv"
        data.write_bytes(table(rows).encode())
        start = time.perf_counter()
        history = []
        for _ in range(4):
            try:
                turn = model(
                    folder,
                    prompt + "\n历史记录=" + dump(history),
                    max(1, 90 - (time.perf_counter() - start)),
                )
            except subprocess.TimeoutExpired:
                r["error"] = "timeout"
                break
            log.append(turn)
            if "usage" not in turn:
                r["error"] = "model unavailable"
                break
            try:
                action = json.loads(turn["answer"])
                if "answer" in action:
                    r["passed"] = action == {"answer": expected}
                    break
                key = action["key"]
                op = action["op"]
                assert (
                    isinstance(key, str)
                    and len(key) == 7
                    and key.isdigit()
                    and 1 <= int(key) <= 1000
                )
                assert op in ["read", "preview"]
                if op == "preview":
                    new = action["quantity"]
                    assert type(new) is int and 0 <= new <= 10000
                t = time.perf_counter()
                if group == "G8":
                    with data.open(encoding="utf8") as f:
                        _, _, old, price = next(
                            row for row in csv.reader(f) if row[0] == key
                        )
                    reply = (
                        dict(
                            id=key,
                            quantity=old,
                            price=price,
                            revenue=str(int(old) * Decimal(price)),
                        )
                        if op == "read"
                        else dict(delta=str((new - int(old)) * Decimal(price)))
                    )
                else:
                    res = cli(
                        folder,
                        "request",
                        file,
                        q=dict(
                            op="read", key=key, fields=["quantity", "price", "revenue"]
                        ),
                    )
                    reply = res["rows"][0]
                    if op == "preview":
                        if reply["quantity"] == str(new):
                            reply = dict(delta="0.00")
                        else:
                            v = cli(
                                folder,
                                "request",
                                file,
                                q=dict(
                                    op=op,
                                    baseRevision=res["revision"],
                                    changes=[
                                        dict(
                                            key=key,
                                            field="quantity",
                                            expect=reply["quantity"],
                                            set=str(new),
                                        )
                                    ],
                                ),
                            )
                            reply = dict(delta=v["derived"][-1]["delta"])
                turn["tool_ms"] = (time.perf_counter() - t) * 1000
            except (KeyError, ValueError, AssertionError, TypeError):
                reply = {"error": "invalid request"}
            turn["reply"] = reply
            history.append([turn.get("answer"), reply])
        r["seconds"] = time.perf_counter() - start
    return r


if __name__ == "__main__":
    for i in range(int(sys.argv[2])):
        for task in ("lookup", "impact", "pair"):
            groups = ["G8", "G6"]
            random.Random(SEED + i + len(task)).shuffle(groups)
            for g in groups:
                path = Path(sys.argv[1]) / f"broker-{i}-{task}-{g}.json"
                if path.exists():
                    continue
                r = trial(g, SEED + i, task)
                write(path, r)
                print(path, r["passed"], r.get("error"), flush=True)
                if "error" in r:
                    sys.exit(1)
