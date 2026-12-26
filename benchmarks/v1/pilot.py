"""Run one isolated synthetic read-only task per Codex CLI invocation."""

import tempfile
import subprocess
import time
import shutil
import random
import sys
import json
from pathlib import Path
from common import sales, table, sheet, EXE, write, money, SEED


def run(kind, seed, task):
    rows = list(sales(1000, seed))
    k, p, q, c = rows[632]
    if task == "lookup":
        prompt = f'查询主键 {k} 的收入。仅返回 JSON 对象 {{"revenue":"金额"}}，金额两位小数。'
        expected = {"revenue": money(q * c)}
    else:
        prompt = f'若把主键 {k} 的销量改为 100，整表总收入变动多少？仅返回 JSON 对象 {{"delta":"金额"}}，新减旧，金额两位小数。'
        expected = {"delta": money((100 - q) * c)}
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        if kind == "csv":
            (root / "sales.csv").write_bytes(
                ("id,product,quantity,price\n" + table(rows)).encode()
            )
            doc = "sales.csv 可用 Python csv 和 Decimal。"
        else:
            (root / "sales.asheet").write_bytes(sheet(rows).encode())
            shutil.copy(EXE, root / "asheet.exe")
            doc = 'sales.asheet 可执行 .\\asheet.exe describe sales.asheet 或将 JSON 管道传给 .\\asheet.exe request sales.asheet，例如 {"op":"read","key":"主键","fields":["quantity","price","revenue"]}。'
        msg = (
            "独立只读测试。只在当前目录使用本地 shell 查询合成数据，禁止联网、写文件或访问其他目录。收入=quantity乘price。"
            + doc
            + prompt
        )
        result = dict(
            model="gpt-6.1-terra",
            effort="high",
            kind=kind,
            seed=seed,
            task=task,
            prompt=msg,
            expected=expected,
            calls=0,
            usage=None,
        )
        t = time.perf_counter()
        try:
            proc = subprocess.run(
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
                cwd=d,
                input=msg.encode(),
                capture_output=True,
                timeout=90,
            )
            result["exit"] = proc.returncode
            for line in proc.stdout.splitlines():
                ev = json.loads(line)
                item = ev.get("item", {})
                if ev["type"] == "turn.completed":
                    result["usage"] = ev.get("usage")
                if ev["type"] == "item.completed":
                    if item["type"] == "command_execution":
                        result["calls"] += 1
                    if item["type"] == "agent_message":
                        result["answer"] = item["text"]
                if ev["type"] == "turn.failed":
                    result["error"] = ev.get("error", {}).get("message", "")[:180]
            if proc.returncode:
                print(proc.stderr.decode(errors="replace")[-350:])
        except subprocess.TimeoutExpired:
            result["error"] = "timeout"
        result["seconds"] = time.perf_counter() - t
        result["passed"] = False
        if result.get("exit") == 0:
            try:
                result["passed"] = json.loads(result.get("answer", "")) == expected
            except ValueError:
                pass
        return result


if __name__ == "__main__":
    out = Path(sys.argv[1])
    for i in range(int(sys.argv[2])):
        for task in ("lookup", "impact"):
            groups = ["csv", "asheet"]
            random.Random(SEED + i + len(task)).shuffle(groups)
            for group in groups:
                path = out / f"{task}-{i}-{group}.json"
                if path.exists():
                    continue
                r = run(group, SEED + i, task)
                write(path, r)
                print(r, flush=True)
                if not r.get("usage"):
                    sys.exit(1)
