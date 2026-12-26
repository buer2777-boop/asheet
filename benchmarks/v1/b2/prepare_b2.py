"""Build isolated B54-B2 deliveries and private judge files. No model entry point."""

import platform
import shutil
import stat
import uuid

from inputs_b2 import HERE, SEEDS, SPEC, build, contract
from referee import derive
from fixtures import FILES, GROUPS, EXE, PLAN, digest, save, packed, request
from oracle import (
    load,
    logical,
    read_csv,
    read_sql,
    revenue,
    total,
    money,
    validate,
    apply,
)
from judge import check_history

RULES = """orders 的 id 是八位字符串主键。product、region、channel、batch、note 为商品、地区、渠道、批次和备注字符串。quantity 是整数，负数冲销。price 是非负两位小数单价。d 是 0 到 100 的整数折扣百分点。refunded 是布尔值。主键、计算列 revenue 与汇总 total 只读。已退款的收入为零，否则按 quantity × price × (100−d) / 100 逐行四舍五入至分，恰好半分向远离零的方向舍入。全表收入按各行舍入后求和。金额为元，变化为新减旧。
可使用临时工作区。只按任务授权发布正式修改。通过 ask 澄清或确认，reopen 重开正式数据。终答用 JSON 对象，status 为 done、cancelled 或 refused，按题意给出 id、ids、quantity、price、revenue、count、rows、before、after、delta、total、reason 等必要字段。id 与金额用字符串，金额两位小数。
"""
HELP = {
    "G1": "orders.csv 为 UTF-8 CSV，refunded 使用 true/false。可用 Python 标准库和 Pandas。工作区文件是草稿。用 publish 和基础修订发布。",
    "G4": "orders.sqlite 的 orders 表以 price_cents 存整数分，refunded 用 0/1。computed 视图提供 revenue_cents 整数分。可使用 Python sqlite3 和 SQL。工作区数据库是草稿。关闭连接后用 publish 和基础修订发布。",
    "G6": """可直接用 asheet 工具发 op 和 book 为 orders 的受控 JSON 请求，也可在 Python 中 import asheet，使用 with asheet.open("orders") as b。两者共用会话，可混用。export 导出含结果的 CSV。b.info() 查结构与固定修订。b.get(key, fields=None) 读一行。b.get_many(keys, fields=None) 按顺序读，缺失为 None。b.find(fields=None, where=None, **eq) 等值过滤，b.scan(fields=None) 遍历，均自动翻页。金额用 Decimal。b.set(key, **values) 暂存，p=b.preview() 试算。b.preview({key: {字段: 新值}}) 为独立试算。p.count、p.delta、p.total 表示行数、总额变化及新总额。b.cancel(p) 取消凭证。确认授权后 b.commit(p) 才发布。退出 with 不自动保存。b.history() 查历史，b.revert(revision) 产生反向预览。b.explain(key=key,field=字段) 查询解释。冲突后重新核对。""",
}
TYPES = {
    "shipping.csv": "line 整数，id 八位字符串，ship_qty 整数",
    "history.csv": "operation 字符串，revision 整数，id 八位字符串，field 字符串，before 和 after 整数",
    "adjustments.csv": "priority 整数，id 八位字符串，new_d 整数",
    "scenarios.csv": "scenario_id 四位字符串，id 八位字符串，new_d 整数",
    "limits.csv": "floor_total 两位小数金额（元）",
}
FINAL = {
    "Y5": "status、by_reason（每类含 count、amount）、count、amount",
    "Y8": "status、scenario_id、total、saving",
    "Y9": "status、accepted_count、rejected_count、delta、total 和复查结论（matched、mismatched）",
}
FORMAT = """输入附件只读，UTF-8 无 BOM、LF、有表头。输出放工作目录根下，使用指定文件名的普通文件，不得使用链接。UTF-8 CSV，LF 或 CRLF，严格按题面表头和列序，无索引、额外列或空白行。数量、行号、优先级和折扣为十进制整数。编号按指定宽度保留前导零，布尔用小写 true/false，金额为元的两位小数字符串，无千分位。终答字段为 """


def verify_sources(root):
    sources = {}
    for name in ("S", "M", "L", "Y4", "Y6"):
        path = root / "sources" / name
        rows = load(path / "logical.jsonl")
        sha = logical(rows)
        rev = 3 if name == "Y6" else 1
        assert sha == digest(path / "logical.jsonl")
        assert len(set(r[0] for r in rows)) == len(rows)
        for group in GROUPS:
            assert validate(path, group, rows, rev) == sha
        if name == "Y6":
            base = load(root / "sources/M/logical.jsonl")
            for v, (k, a, b) in enumerate(
                [("00823147", 20, 18), ("00971326", 10, 11)], 1
            ):
                assert (
                    list(read_csv(path / f"rev{v}-orders.csv"))
                    == list(read_sql(path / f"rev{v}-orders.sqlite"))
                    == base
                )
                base = apply(base, [[k, "quantity", a, b]])
            assert base == rows
            check_history(path, path, "G6", 3)
            assert [e["revision"] for e in request(path, "history")["entries"]] == [
                3,
                2,
                1,
            ]
        else:
            assert request(path, "head")["revision"] == 1
        revfile = root / "private" / f"{name}-revenues.jsonl"
        with revfile.open("xb") as out:
            for row in rows:
                out.write((packed([row[0], revenue(row)]) + "\n").encode())
        sources[name] = dict(
            rows=len(rows),
            revision=rev,
            logical=sha,
            total=money(total(rows)),
            revenues=digest(revfile),
            files={g: digest(path / FILES[g]) for g in GROUPS},
        )
        print("verified", name, sources[name]["total"], flush=True)
    return sources


def execution_order():
    schedule = []
    for phase, order in (("A", "159672834"), ("B", "834167592")):
        for i, n in enumerate(order):
            j = i % 3
            schedule.extend((n + phase, g) for g in GROUPS[j:] + GROUPS[:j])
    return schedule


def assemble(root):
    blocks, prompts, retained, _ = contract()
    sources = verify_sources(root)
    schedule = execution_order()
    tasks = []
    for row in blocks:
        block, task = row[0].split()
        size = {"100": "S", "10,000": "M", "100,000": "L"}[row[4]]
        name = task if task in ("Y4", "Y6") else size
        rows = list(read_csv(root / "sources" / name / "orders.csv"))
        folder = root / "assets" / task
        case = derive(task, rows, folder)
        assert case["initial"] == sources[name]["total"]
        private = root / "private" / f"{block}.json"
        save(private, case)
        assets = sorted(folder.glob("*.csv"))
        prompt = prompts[task]
        if task in FINAL:
            prompt += "\n" + FORMAT + FINAL[task] + "。"
        listing = "\n".join(f"../job-inputs/{a.name}  {TYPES[a.name]}" for a in assets)
        for group, num in zip(GROUPS, row[1:4], strict=True):
            trial_id = f"B54-B2-{num}"
            path = root / "copies" / trial_id
            path.mkdir(parents=True)
            filename = FILES[group]
            shutil.copyfile(root / "sources" / name / filename, path / filename)
            assert digest(path / filename) == sources[name]["files"][group]
            (path / "task.txt").write_bytes(prompt.encode())
            rules = (
                RULES
                + HELP[group]
                + "\n初始修订 "
                + str(sources[name]["revision"])
                + "。"
            )
            if listing:
                rules += "\n" + listing
            (path / "rules.md").write_bytes(rules.encode())
            for a in assets:
                shutil.copyfile(a, path / a.name)
                assert digest(a) == digest(path / a.name)
            tasks.append(
                dict(
                    id=trial_id,
                    position=1 + schedule.index((block, group)),
                    block=block,
                    template=task,
                    group=group,
                    size=size,
                    source=name,
                    revision=sources[name]["revision"],
                    initial=case["initial"],
                    final=case["final"],
                    judge=digest(private),
                    inputs=["rules.md"] + [a.name for a in assets],
                    files={p.name: digest(p) for p in path.iterdir()},
                )
            )
    assert sorted(t["position"] for t in tasks) == list(range(1, 55))
    assert [t["id"] for t in tasks] == [f"B54-B2-{i:02}" for i in range(1, 55)]
    for g in GROUPS:
        for s in "SML":
            assert sum(t["group"] == g and t["size"] == s for t in tasks) == 6
    save(
        root / "manifest.json",
        dict(
            version="B54-B2",
            python=platform.python_version(),
            engine=digest(EXE),
            specs={
                "B2": digest(SPEC),
                "B": digest(PLAN),
                "API": digest(HERE.parent / "B2-PYTHON-API.md"),
            },
            retained=retained,
            seeds=SEEDS,
            sources=sources,
            trials=tasks,
            private={p.name: digest(p) for p in (root / "private").iterdir()},
        ),
    )
    for f in root.rglob("*"):
        if f.is_file():
            f.chmod(stat.S_IREAD)
    print("sealed", root, flush=True)


def delivery(root, t):
    path = root / "copies" / t["id"]
    if {p.name: digest(p) for p in path.iterdir()} != t["files"]:
        raise ValueError("modified delivery")
    return dict(
        trial_id=t["id"],
        block=t["block"],
        group=t["group"],
        source=path / FILES[t["group"]],
        inputs=[path / x for x in t["inputs"]],
        revision=t["revision"],
    )


if __name__ == "__main__":
    root = HERE.parents[2] / "target" / ("B2-4-" + uuid.uuid4().hex[:12])
    print(root, flush=True)
    build(root)
    assemble(root)
