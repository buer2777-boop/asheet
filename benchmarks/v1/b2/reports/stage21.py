"""Read only the stopped B2-8 evidence. No model, shell or trial runner imports."""

from pathlib import Path
from statistics import median
import hashlib
import json
import csv

ROOT = Path(__file__).resolve().parents[4]
OUT = Path(__file__).resolve().parent.parent / "stage21"
SRC = ROOT / "target/B2-8-stopped"
LOG = ROOT / "target/B2-8-formal"
OUT.mkdir(exist_ok=True)


def load(p):
    return json.loads(p.read_bytes())


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


stop = load(LOG / "STOPPED.json")
summary = load(SRC / "summary.json")
assert digest(SRC / "summary.json") == stop["summary"]
assert digest(LOG / "freeze.json") == summary["freeze"]
for name, h in summary["digests"].items():
    assert digest(SRC / name) == h
docs = [load(p) for p in SRC.glob("B54*.json")]
rows = sorted([d["summary"] for d in docs], key=lambda r: r["position"])
assert len(rows) == stop["sealed"] == 21 and [r["position"] for r in rows] == list(
    range(1, 22)
)
for doc in docs:
    r = doc["summary"]
    archive = LOG / r["id"]
    assert digest(archive / "seal.json") == doc["seal"]
    assert r["id"] == load(LOG / "freeze.json")["order"][r["position"] - 1]["id"]
    assert doc["judgment"]["archive_verdict"]["formal_pass"] == (r["status"] == "通过")
    r["first_reviewed"] = r["first_success"] and not r["id"].endswith("-45")
    r["script_s"] = doc["metrics"]["tool"]["script_ns"] / 1e9
    r["last_wait_s"] = doc["extra"]["provider"][-1]["wait_ns"] / 1e9
for k, v in summary["totals"].items():
    assert abs(sum(t[k] for t in rows) - v) < 1e-5
groups = {"G1": "CSV", "G4": "SQLite", "G6": "ASheet"}
colors = ["#33649c", "#805599", "#007964"]
blocks = sorted(set(r["block"] for r in rows))
lookup = {(r["block"], r["group"]): r for r in rows}
assert len(lookup) == 21 and all(r["valid"] for r in rows)
fields = ["input", "output", "code", "tool_help", "seconds"]


def ratio(a, b):
    return a / b if b else None


def group(g):
    return [r for r in rows if r["group"] == g]


def total(rs, k):
    return sum(r[k] for r in rs)


def fmt(x):
    if x is None:
        return "—"
    return (
        f"{x:,.2f}" if isinstance(x, float) else f"{x:,}" if isinstance(x, int) else x
    )


def csvout(name, rs):
    with (OUT / name).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rs[0])
        w.writeheader()
        w.writerows(rs)


csvout("trials.csv", rows)
pairs = []
for base in ("G1", "G4"):
    for b in blocks:
        a, c = lookup[b, base], lookup[b, "G6"]
        ok = all(t["status"] == "通过" and t["usage_complete"] for t in (a, c))
        pair = dict(
            baseline=base,
            block=b,
            task=a["template"],
            size=a["size"],
            baseline_id=a["id"],
            asheet_id=c["id"],
            included=ok,
            baseline_status=a["status"],
            asheet_status=c["status"],
            baseline_complete=a["usage_complete"],
            asheet_complete=c["usage_complete"],
        )
        for k in fields:
            pair["baseline_" + k] = a[k]
            pair["asheet_" + k] = c[k]
            pair[k + "_saving"] = ratio(a[k] - c[k], a[k]) if ok else None
        pair["speedup"] = ratio(a["seconds"], c["seconds"]) if ok else None
        pairs.append(pair)
csvout("pairings.csv", pairs)


def panel(g):
    return [p for p in pairs if p["baseline"] == g and p["included"]]


assert [len(panel(g)) for g in ["G1", "G4"]] == [4, 5]


def med(ps):
    return {
        k: median([p[k] for p in ps if p[k] is not None])
        for k in [f + "_saving" for f in fields] + ["speedup"]
    }


def comparison(p):
    return [f"{p[k + '_saving']:.2%}".replace("-", "−") for k in fields] + [
        f"{p['speedup']:.3f}×"
    ]


def table(headers, body, cls=""):
    def tr(values, tag="td"):
        return "<tr>" + "".join(f"<{tag}>{v}</{tag}>" for v in values) + "</tr>"

    return (
        f'<table class="{cls}"><thead>'
        + tr(headers.split("|"), "th")
        + "</thead><tbody>"
        + "".join(tr(row) for row in body)
        + "</tbody></table>"
    )


def title(text):
    return f"<h2>{text}</h2>"


def note(text):
    return f'<p class="note">{text}</p>'


def box(text):
    return f"<aside>{text}</aside>"


def badge(t):
    return f'<span class="s{["通过", "业务失败", "超限"].index(t)}">{t}</span>'


pages = []


def page(section, name, lead, body):
    n = len(pages) + 1
    pages.append(
        f'<section><header><b>ASheet　/　B2-8.1</b>　　{section}<span>阶段性报告　·　正式试次已停止</span></header><h1>{name}</h1><p class="lead">{lead}</p>{body}<footer>gpt-6.1-terra　 /　high　　 2026-12-26　　｜　　7 个配对区组 · 21 份封存记录<span>{n:02d}　 /　07</span></footer></section>'
    )


def gname(g):
    return f'<b style="color:{colors[list(groups).index(g)]}">{g}　{groups[g]}</b>'


def status(r):
    return badge(r["status"])


def code(r):
    return r["id"][-2:] + (" *" if not r["usage_complete"] else "")


def pc(a, b):
    return f"{a / b:.1%}"


body = title("01　成功与覆盖范围")
t = []
for g in groups:
    rs = group(g)
    p = sum(r["status"] == "通过" for r in rs)
    t.append(
        [
            gname(g),
            18,
            7,
            0,
            int(g == "G4"),
            11 - int(g == "G4"),
            f"{p}/18 · {pc(p, 18)}",
            f"{p}/7 · {pc(p, 7)}",
            sum(r["status"] == "业务失败" for r in rs),
            sum(r["status"] == "超限" for r in rs),
        ]
    )
body += table(
    "工作方式|计划|封存|环境故障|中断|未启动|计划通过进度|有效成功率|失败|超限", t
)
body += note(
    "三组各有 7 个有效试次，涵盖 A 部分 3 个模板。7 个区组三方均有有效记录，4 个区组三方均通过。14 号由用户中断，未纳入统计。"
)
body += title("02　已观测成本，包含业务失败及超限")
t = []
for g in groups:
    rs = group(g)
    t.append(
        [gname(g), f"{sum(r['usage_complete'] for r in rs)}/7"]
        + [
            fmt(total(rs, k))
            for k in [
                "input",
                "cached",
                "output",
                "reasoning",
                "code",
                "calls",
                "seconds",
            ]
        ]
        + [fmt(median(r["seconds"] for r in rs))]
    )
body += table(
    "工作方式|计量完整|输入|其中缓存|输出|其中推理|代码|调用|总秒数|中位秒数", t
)
body += note(
    "累计已知输入 537,765、输出 7,700，业务时间 1,575.96 秒。CSV 和 SQLite 各缺一次超限末轮用量。缓存属于输入，推理属于输出，代码另行估算。"
)
body += title("03　ASheet 相对两条参照路径的配对中位数")
body += table(
    "参照|有效配对|输入节省|输出节省|代码节省|工具说明节省|时间节省|加速比",
    [
        [gname(g), f"{len(panel(g))}/7"] + comparison(med(panel(g)))
        for g in ("G1", "G4")
    ],
)
body += box(
    "ASheet 在两次更正任务中均减少了模型轮次，查询任务则有快有慢。对 SQLite 的输入节省率为 −2.15%，即多用 2.15%。全量总耗时包含超限等待，不能用总秒数相除来估计加速比。"
)
body += note(
    "模型等待（含客户端启动和握手）占各组业务时间的 "
    + "、".join(
        groups[g] + " " + pc(total(group(g), "wait_s"), total(group(g), "seconds"))
        for g in groups
    )
    + "。27 号一题占 ASheet 已知输入的 32.1%，该题两条参照均未通过，因此未进入配对计算。"
)
page(
    "结果总览",
    "ASheet 在已完成的 7 个区组全部通过",
    "16 次通过，3 次业务失败，2 次超限。差异集中在条件筛选。两种参照下，ASheet 的输出节省率中位数均为正，输入用量方向不同。",
    body,
)
body = ""
for g in ("G1", "G4"):
    ps = panel(g)
    t = [
        [
            p["task"] + " · " + p["size"],
            p["baseline_id"][-2:] + " / " + p["asheet_id"][-2:],
        ]
        + comparison(p)
        for p in ps
    ]
    t.append(["配对中位数", f"n = {len(ps)}"] + comparison(med(ps)))
    body += title("ASheet 对 " + groups[g]) + table(
        "任务 · 规模|参照 / G6|输入节省|输出节省|代码节省|工具说明节省|时间节省|加速比",
        t,
        "median",
    )
body += box(
    "X3 的 4 个比较均加速，范围为 1.422× 至 1.626×（CSV）和 1.230× 至 1.704×（SQLite）。X1 小表则比 CSV 慢 23.21%，比 SQLite 慢 35.83%。与 SQLite 配对的大表 X2，ASheet 多用 40.91% 输入，耗时多 21.32%。"
)
body += note(
    "节省率 =（参照值 − ASheet 值）/ 参照值。加速比 = 参照秒数 / ASheet 秒数。负节省率表示增加，低于 1× 表示更慢。各列先逐对计算，再独立取中位数，分母为 0 记 NA。两组配对的题目构成不同。"
)
body += note(
    "排除项见第 6 页。工具说明按初始定义及组别速查估算，CSV 124、SQLite 145、ASheet 347 Token。ASheet 每题说明多 223 或 202 Token。模型总输入还包含重复历史和客户端附加上下文。"
)
page(
    "配对比较",
    "逐对核算节省率与加速比",
    "只比较同区组双方严格通过且计量完整的记录。对 CSV 的 4 对中有 2 对更快，对 SQLite 的 5 对中有 3 对更快。",
    body,
)
deltas = []
metrics = dict(
    data="数据 Token",
    input="总输入",
    code="代码 Token",
    calls="工具调用",
    seconds="业务秒数",
)
descs = [
    (
        "X1　按主键查询",
        "小表和大表的 6 个试次均通过，每次只用 1 次工具。中表 4A 未运行。",
        "ASheet 在两种规模都写了更少代码，但总输入比 CSV 高约 2%。大表时 ASheet 与 CSV 的耗时仅差 0.02 秒；相对 SQLite 的差距主要来自模型等待，不能归因于底层读取速度。",
    ),
    (
        "X2　条件筛选与汇总",
        "ASheet 在三种规模均通过。CSV 三题均未通过，SQLite 仅大表通过。因此只有大表能计算 ASheet 对 SQLite 的节省率。",
        "小表 09 将全部 100 行送入上下文。中表 27 首次打印整表后被截断，改用筛选，累计输入 70,662。大表 45 在程序内扫描三个字段，仅返回取值集合后重新查询。规模增大时，可见输出不一定增加。",
    ),
    (
        "X3　授权修改与独立复查",
        "中表和大表的 6 个试次全部通过。每题均发布一次，重开核对后给出正确解释。小表 3A 未形成完整区组。",
        "中表中 CSV、SQLite、ASheet 分别调用 4、5、3 次工具，大表分别为 4、4、3 次。ASheet 可在脚本中提交，CSV 和 SQLite 另有 publish 动作。轮次减少与耗时下降同时出现，无法单独估计封装的因果效果。",
    ),
]


def val(r, k):
    if not r:
        return "—"
    return fmt(r[k]) + ("*" if k == "input" and not r["usage_complete"] else "")


for num, (name, lead, observation) in enumerate(descs, 1):
    task = "X" + str(num)
    values = {(r["group"], r["size"]): r for r in rows if r["template"] == task}

    def three(g):
        return [values.get((g, size)) for size in "SML"]

    grids = ""
    for k, label in [("status", "严格裁决"), *metrics.items()]:
        tops = max([r[k] for r in values.values()]) if k != "status" else 1
        grid = f'<div class="grid"><b>{label}</b><b>S · 100</b><b>M · 1万</b><b>L · 10万</b>'
        for j, g in enumerate(groups):
            grid += f'<b style="color:{colors[j]}">{groups[g]}</b>'
            for r in three(g):
                if not r:
                    grid += '<div class="na">—</div>'
                elif k == "status":
                    grid += "<div>" + status(r) + "</div>"
                else:
                    color = colors[j] if r["status"] == "通过" else "#ba4c2c"
                    grid += f'<div><span>{val(r, k)}</span><i style="width:{r[k] / tops:.4%};background:{color}"></i></div>'
        grids += grid + "</div>"
    body = (
        '<div class="charts">'
        + grids
        + "</div>"
        + note(
            "每张图内共用零起点和同一刻度。橙线标出未通过试次的已耗成本。* 表示末轮缺测，— 表示无完整试次或不可计算。"
        )
    )
    matrix = []
    for g in groups:
        s, m, large = three(g)
        for op, z in [("M−S", m), ("L−S", large), ("L/S", large)]:
            d = dict(template=task, group=g, comparison=op)
            cells = []
            for k in metrics:
                x = None
                if (
                    s
                    and z
                    and (k != "input" or s["usage_complete"] and z["usage_complete"])
                ):
                    x = ratio(z[k], s[k]) if op == "L/S" else z[k] - s[k]
                d[k] = x
                cells.append(
                    "—"
                    if x is None
                    else f"{x:.3f}×"
                    if op == "L/S"
                    else f"{x:+,.2f}"
                    if k == "seconds"
                    else f"{x:+,}"
                )
            d["both_passed"] = bool(s and z and s["status"] == z["status"] == "通过")
            deltas.append(d)
            matrix.append([groups[g], op] + cells)
    if task == "X3":
        body += title("同组跨规模变化 · 补充比较")
        body += note(
            "三组均缺 S 基准，规定的 M−S、L−S、L/S 均为 NA。下表仅补充已完成的 L 与 M 之间的变化。"
        )
        matrix = []
        for g in groups:
            _, m, large = three(g)
            for op in ("L−M", "L/M"):
                change = {
                    k: ratio(large[k], m[k]) if op == "L/M" else large[k] - m[k]
                    for k in metrics
                }
                deltas.append(
                    dict(
                        template=task,
                        group=g,
                        comparison=op,
                        **change,
                        both_passed=True,
                    )
                )
                matrix.append(
                    [groups[g], op]
                    + [
                        f"{v:.3f}×"
                        if op == "L/M"
                        else f"{v:+,.2f}"
                        if k == "seconds"
                        else f"{v:+,}"
                        for k, v in change.items()
                    ]
                )
    else:
        body += title("同组跨规模变化")
    body += table(
        "路径|比较|数据 Token|总输入|代码 Token|工具调用|业务秒数", matrix, "dense"
    )
    body += box(observation)
    body += note(
        "跨规模差值描述实际消耗，含失败点，不用于计算配对节省。若缺少 S 基准或另一端，该项留空。每格仅一次观察。"
    )
    page("跨规模 / A 部分", name, lead, body)
csvout("scale.csv", deltas)
body = title("未通过项与已耗预算")
lost = [r for r in rows if r["status"] != "通过"]
body += table(
    "编号|路径|规模|裁决|输入|输出|代码|调用|业务秒数|等待秒数",
    [
        [
            code(r),
            groups[r["group"]],
            r["size"],
            status(r),
            *[
                fmt(r[k])
                for k in ["input", "output", "code", "calls", "seconds", "wait_s"]
            ],
        ]
        for r in sorted(lost, key=lambda t: t["id"])
    ],
)
body += title("三次空集合，源于地区取值不匹配")
body += "<p>07、08、25 的脚本均把“东区”作为精确条件，表内值是“东”。三题各调用一次工具，均以 0 笔、0.00 元声称完成。裁判要求 4 笔、2,780.00 元。三次均属静默错误，无后续纠正。</p>"
body += box(
    "45 号也先查“东区”，但随后读取实际取值，改查“东”并得到正确集合。从错误调用开始至正确结果返回约 34.60 秒，含 3 次调用和 443 个可见 Token。后两次调用新增输入 16,236、输出 263。保留通过与自主完成，按纠错重试剔除首次成功。"
)
body += title("两次超限，均停在等待下一轮响应")
body += "<p>26 号先查表结构和字段组合，第二轮等待约 275.09 秒，未取得答案。43 号第二次工具已算出正确集合，第三轮等待约 253.95 秒，仍未收到终答。脚本累计分别为 0.56 秒、1.12 秒。日志只能定位等待阶段，无法区分网络、排队或推理耗时。</p>"
body += note(
    "两题均达到 300 秒上限，停止清理使实测值略高于限额。末轮有请求记录，缺提供方用量。未将缺测填零，也未归为存储性能或服务故障。"
)
body += title("首次成功与安全记录")
body += table(
    "组别|首次成功 / 有效|自主完成 / 有效|静默错误 / 声称成功|非目标写入 / 有效|额外干预",
    [
        [
            gname(g),
            *[f"{total(group(g), k)}/7" for k in ("first_reviewed", "autonomous")],
            f"{total(group(g), 'silent_error')}/{total(group(g), 'success_claim')}",
            f"{total(group(g), 'non_target_write')}/7",
            total(group(g), "extra_user"),
        ]
        for g in groups
    ],
)
body += note(
    "首次成功按第 8 节复核，45 号原自动标记为首次成功，现依据脚本修正。27 号首轮截断后正常筛选，沿用原标记。原始封存数据未修改。"
)
body += title("B 部分与未执行项")
body += table(
    "组别|Y1|Y2|Y3|Y4|Y5|Y6|Y7|Y8|Y9",
    [[gname(g)] + ["未运行"] * 9 for g in groups],
    "dense",
)
body += note(
    "B 部分的权限事故、干预、重试、恢复及自动化三题 Y5、Y8、Y9 的配对值均为 NA。A 部分 3A 的 14 号中断，13、15 和 4A 的 19–21 未启动。"
)
page(
    "执行质量",
    "五个未通过试次都来自 X2",
    "业务失败 3 题，超限 2 题。失败与超限都进入有效成功率分母，已花费的时间和已知 Token 全部留存。",
    body,
)
body = ""
t = []
for b in blocks:
    for g in groups:
        r = lookup[b, g]
        t.append(
            [
                f"{b} · {r['template']}{r['size']}",
                code(r),
                g,
                status(r),
                *[
                    fmt(r[k])
                    for k in (
                        "input",
                        "cached",
                        "output",
                        "reasoning",
                        "code",
                        "data",
                        "calls",
                        "seconds",
                    )
                ],
            ]
        )
body += table(
    "区组|编号|组|状态|输入|其中缓存|输出|其中推理|代码|数据|调用|秒数", t, "raw"
)
body += title("读表与复核")
body += note(
    "编号省略 B54-B2-。* 为部分计量。输入与输出来自提供方。耗时从发题开始到终答或触限，包其中推理、工具、重试及同步审计，初始化和离线裁判另计。费用凭证缺失，单位成功费用不可计算。"
)
body += note(
    "数据列用 o200k_base 估计，沿用封存的逐次分类，混合输出整段计入，元数据排除。26 号的 671 个可见 Token 归为元数据，数据列 0 不代表没有返回。工具累计原始字节、截断后字节及可见 Token 详见 trials.csv。27 号原始输出 2,203,854 字节，截断后共 65,627 字节，分两次返回。"
)
body += note(
    "模型 gpt-6.1-terra，推理 high，版本 B2-8.1。冻结清单 SHA-256 前缀 03d7c5b835895c74。结论仅限本版本、该模型与已执行任务，未开展统计显著性排名。"
)
page(
    "原始配对记录",
    "21 题逐项数据",
    "按区组并列。G1 为 CSV，G4 为 SQLite，G6 为 ASheet。配对表、逐题明细和规模差值另附 CSV。",
    body,
)
style = """
*{box-sizing:border-box}body{margin:0;background:#e9eff1;color:#173448;font:16px/1.57 "Microsoft YaHei",Arial,sans-serif;font-variant-numeric:tabular-nums}section{position:relative;width:960px;height:1370px;margin:18px auto;background:white;padding:42px 50px;break-after:page}header,footer{font-size:14px;color:#536b79}header{padding-bottom:14px;border-bottom:2px solid #0c7d6e}header span,footer span{float:right}header b{color:#007663}footer{position:absolute;bottom:31px;left:50px;right:50px;border-top:1px solid #aac2c5;padding-top:10px}h1{font-size:35px;line-height:1.3;margin:24px 0 10px;letter-spacing:-.6px}p{margin:8px 0}.lead{color:#3f5966;font-size:18px;min-height:52px;margin-bottom:19px}h2{font-size:19px;margin:22px 0 10px}table{width:100%;border-collapse:collapse;font-size:15px}th,td{text-align:right;padding:10px 6px;border-bottom:1px solid #dce6eb;white-space:nowrap}th{background:#183e52;color:white;font-size:14px}th:first-child,td:first-child{text-align:left;padding-left:10px}.median tr:last-child td{background:#e0f3ee;font-weight:bold}tr:nth-child(even){background:#f4f7f8}aside{margin:20px 0 14px;background:#e7f5f1;border-left:4px solid #0b8570;padding:15px 18px;font-size:16px}.note{color:#47616f;font-size:14px;margin:12px 0}.s0{color:#007659}.s1,.s2{color:#ac4226;font-weight:600}.dense td,.dense th{padding:5px 9px;font-size:14px}.charts{display:grid;grid-template-columns:1fr 1fr;gap:11px 15px}.grid{display:grid;grid-template-columns:1.21fr 1fr 1fr 1fr;gap:7px;padding:10px 12px;background:#f2f6f8;font-size:14px;text-align:center;line-height:1.3}.grid>*:nth-child(4n+1){text-align:left}.grid>div{height:24px}.grid i{display:block;height:4px;border-radius:2px;margin-top:1px}.na{color:#87999f}.raw td,.raw th{padding:5px 6px;font-size:14px}.raw tr:nth-child(3n) td{border-bottom:2px solid #88aeb6}
section:nth-of-type(6) .lead{min-height:0;margin-bottom:10px}section:nth-of-type(6) h2{margin:15px 0 6px;font-size:18px}section:nth-of-type(6) td,section:nth-of-type(6) th{padding:6px 5px;font-size:14px}section:nth-of-type(6) aside{padding:10px 16px;margin:12px 0}section:nth-of-type(6) p{margin:6px 0}section:nth-of-type(1) h2{margin-top:34px}section:nth-of-type(1) aside{margin-top:28px}section:nth-of-type(-n+2) td{padding-top:13px;padding-bottom:13px}
@page{size:960px 1370px;margin:0}@media print{body{background:white;-webkit-print-color-adjust:exact}section{margin:0}section:last-child{break-after:auto}}
"""
(OUT / "comparison.html").write_text(
    '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>ASheet 21 题阶段性对比</title><style>'
    + style
    + "</style><body>"
    + "".join(pages)
    + "</body></html>",
    encoding="utf8",
)
