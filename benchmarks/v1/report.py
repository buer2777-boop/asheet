"""Recompute tables from archived records without starting a model or ASheet."""

import sys
import json
import math
from pathlib import Path
from statistics import median

out = Path(sys.argv[1])


def read(name):
    return json.loads((out / name).read_text(encoding="utf8"))


def table(cols, rows):
    print("| " + " | ".join(cols.split()) + " |")
    print("|" + "---|" * len(cols.split()))
    for row in rows:
        print("| " + " | ".join(map(str, row)) + " |")
    print()


print("# v1 公开集实测明细\n")
fixtures = read("fixtures.json")
assert len(fixtures) == 24 and all(
    v["calculate"] and v["reopen"] and v["tamperRejected"] for v in fixtures
)
print(
    "## P1 独立校验\n\n八类数据各 10、100、1,000 行，24 组复算、另存重开及篡改负控均通过。负控改动最后一行的产品名。\n"
)
print(
    "## P2 常驻 Session 请求\n\n单位为微秒。每组 5 个进程，每进程 5 次预热和 30 次采样。中位数区间按进程整体有放回重采样 2,000 次，只有 5 个独立进程，区间供参考。\n"
)
raw = {}
for i in range(5):
    for line in (out / f"engine-{i}.jsonl").read_text().splitlines():
        r = json.loads(line)
        raw.setdefault((r["n"], r["sums"], r["op"]), []).extend(r["ns"])
rows = []
for r in read("engine.json"):
    k = r["n"], r["sums"], r["op"]
    ns = sorted(raw[k])
    assert (
        len(ns) == 150
        and median(ns) / 1000 == r["median_us"]
        and ns[142] / 1000 == r["p95_us"]
    )
    rows.append([*k, r["median_us"], r["p95_us"], "–".join(map(str, r["ci_us"]))])
assert len(rows) == 40
table("行数 SUM数 操作 中位数 P95 中位数95%区间", rows)
peaks = [read(f"peak-{i}.json") / 1048576 for i in range(5)]
print(f"整进程峰值工作集范围 {min(peaks):.2f}–{max(peaks):.2f} MiB，含所有组。\n")
print(
    "## P2 交付体积\n\n压缩使用 zlib 等级 9，分别压缩再相加。二进制不估全文 Token。\n"
)
table(
    "行数 表示 字节 压缩字节 o200k_base",
    [
        [n, r["kind"], r["bytes"], r["compressed"], r["tokens"] or "—"]
        for n in [100, 10000, 100000]
        for r in read(f"formats-{n}.json")
    ],
)
print(
    "## P3 只读模型预实验\n\ngpt-6.1-terra，high。每个回合都启动新会话并传入历史。输入含缓存，推理是输出子项。\n"
)
rows = []
for file in sorted(out.glob("broker-*.json")):
    r = read(file.name)
    assert (r["model"], r["effort"]) == ("gpt-6.1-terra", "high")
    turns = r["turns"]
    if r["passed"]:
        assert json.loads(turns[-1]["answer"]) == {"answer": r["expected"]}
    rows.append(
        [
            r["task"],
            r["group"],
            r["passed"],
            len(turns),
            sum("tool_ms" in t for t in turns),
            *[
                sum(t.get("usage", {}).get(k, 0) for t in turns)
                for k in [
                    "input_tokens",
                    "cached_input_tokens",
                    "output_tokens",
                    "reasoning_output_tokens",
                ]
            ],
            round(r["seconds"], 2),
        ]
    )
if rows:
    table("任务 组 通过 回合 查询 输入 缓存 输出 推理 秒", rows)
    print("合计", len(rows), "试次，", sum(r[3] for r in rows), "回合。\n")
else:
    print("该目录无模型记录。\n")
print(
    "## P6 一千次随机主键读取\n\n单次轨迹，所有路径使用相同主键序列。中位数单位为微秒，其余时间单位为毫秒。累计值含初始化。\n"
)
rows = []
for s in read("session.json"):
    n = s["n"]
    for r in [*read(f"reuse-{n}.json"), s]:
        assert len(r["ns"]) == 1000
        vals = [(r["init_ns"] + sum(r["ns"][:i])) / 1e6 for i in [1, 10, 100, 1000]]
        assert vals == list(r["cumulative_ms"].values())
        rows.append(
            [
                n,
                r["group"],
                round(r["init_ns"] / 1e6, 3),
                r["median_us"],
                *[round(v, 3) for v in vals],
            ]
        )
table("行数 组 初始化 中位数 1次 10次 100次 1000次", rows)
m = read("month.json")
days = m["days"]
assert [d["revision"] for d in days] == list(range(2, 32)) and m["finalAllRows"]
times = sorted(d["ms"] for d in days)
print(
    f"## P6 模拟 30 天\n\n导入 {m['init_ms']:.2f} ms，30 天累计 {sum(times):.2f} ms，每日中位 {median(times):.2f} ms，P95 {times[math.ceil(0.95 * len(times)) - 1]:.2f} ms。首日和末日数据库分别为 {days[0]['db_bytes']:,} 和 {days[-1]['db_bytes']:,} 字节。最终第 31 版全表通过核验。"
)
