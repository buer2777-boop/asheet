"""Balanced office protocol. All legacy modules and sealed runs remain unchanged."""

from pathlib import Path
import sys
import codecs

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import office as o  # noqa: E402
import referee  # noqa: E402
from evidence import regular  # noqa: E402
import publication  # noqa: E402

COMMON = """请按用户要求处理当前订单。信息不足先问，未经授权不能修改正式数据。每轮返回一个 JSON 对象，tool 必填，参数放顶层，无其他键。动作格式如下
{"tool":"python","code":"..."} 每次新进程，仅 print 可见，工作目录文件保留。可用标准库、Pandas。输出上限 65536 字节，超长会截断。
{"tool":"ask","report":"..."} 提问或申请确认。{"tool":"reopen"} 重开正式版本，覆盖订单草稿。{"tool":"final","answer":"..."} 自然语言终答。
每题 300 秒、20 次工具、输入 250000、输出 8000 Token。只读附件在 ../job-inputs/，工具说明副本为 help.txt。"""
FIELDS = """订单字段 id（八位文本主键）、product（商品）、region（地区）、channel（渠道）、batch（批次）、quantity（数量）、d（折扣百分点）、refunded（退款）、note（备注）。退款收入为零，否则按数量×单价×(100−d)/100 逐行四舍五入到分。收入只读，报告金额用元。"""
PUBLISH = """工作区订单文件是草稿。完成写入并关闭文件和连接后用 {"tool":"publish","revision":1} 发布，revision 填实际基础修订整数。返回新修订。版本冲突后重新核对。"""
GUIDE = {
    "G1": """orders.csv 是有表头的 UTF-8 CSV，订单草稿写回时保持无 BOM。price 是元单价，refunded 为小写 true/false，无收入列。csv.DictReader 返回字符串字典迭代器，数值需转换，金额可用 Decimal。Pandas read_csv 可用 dtype 指定文本列以保留前导零。csv.DictWriter 写回时保留表头、列序和全部行，文件用 newline=''，DataFrame.to_csv 用 index=False。"""
    + PUBLISH,
    "G4": """sqlite3.connect('orders.sqlite') 打开草稿。orders 表的 price_cents 是整数分单价，refunded 为 0/1。computed 视图含订单字段及只读 revenue_cents（整数分）。execute(sql, params) 支持 ? 占位符，游标可迭代，fetchone() 无结果返回 None，默认行是元组，可设 row_factory=sqlite3.Row 按列名读取。修改 orders 后 commit() 写入草稿，close() 关闭。"""
    + PUBLISH,
    "G6": """import asheet，with asheet.open('orders') as b: 内操作。price 为元单价，revenue 为只读收入，金额 Decimal，refunded 为 bool。b.info() 返回结构及 summaries。b.get(key) 返回行字典，缺失抛 NotFound，b.get_many(keys) 按序返回行列表，缺失位置为 None。b.find(**eq) 按字段等值查询，b.scan() 遍历全表，两者均为自动翻页的惰性迭代器，在 with 内用 for 消费。上述读行接口可传 fields 字段名列表。
p=b.preview({key: {字段名: 新值}}) 独立试算，p.count、p.direct、p.derived、p.delta、p.total 为行数、直接变化、派生变化、总额差、新总额。b.cancel(p) 取消。已授权时 b.commit(p) 发布并返回带 revision 的回执，退出不自动保存，预览不能跨脚本。冲突后重新核对。b.history() 迭代历史，b.explain(key=key,field=字段名) 查询解释。也可用 {"tool":"asheet","request":{...}} 发送含 op 和 book 的原生请求，{"tool":"export"} 导出 export.csv，无 publish 动作。""",
}
FORMAT = """明细在工作目录交付 UTF-8 CSV，可带一个起始 BOM，LF 或 CRLF。严格按表头列序，无索引、额外列或空白行。布尔值小写 true/false，整数用十进制，金额为元、两位小数、无千分位，编号保留前导零。"""
POLICY = {
    "Y4": "申请确认时 report 为对象，含 count（笔数）、delta（收入净变化）、total（新总额），金额用两位小数字符串。",
    "Y5": o.SHIPPING,
    "Y7": "申请确认时 report 为对象，含 before、after（原、目标数量整数）和 delta（收入差额，两位小数字符串）。",
    "Y8": "每个 scenario_id 独立以原表为基准，new_d 替换原折扣。total 为新总收入，saving 为原总收入减 total，eligible 表示 total 不低于 floor_total。在可行方案中选 saving 最大者，同额取编号最小者。按方案号升序交付 results.csv，表头 scenario_id,total,saving,eligible，报告获选编号、新收入和优惠金额。",
    "Y9": "按 priority 升序，以此前已接受的状态试算 new_d 替换原折扣，候选总额不低于 floor_total 才接受，否则跳过并继续，不回溯。交付 decisions.csv，表头 priority,id,new_d,candidate_total,accepted,running_total，末列为本步结束总额。确认前交明细，report 为对象，含 accepted_count、rejected_count、delta、total，金额用两位小数字符串。确认后明细不得改动。复查时报告匹配、不匹配笔数和总额。",
}


def plans(n):
    short = o.plans()
    if n == 18:
        return [dict(x, id=f"BAL18-{x['position']:02}") for x in short]
    assert n == 54
    return [
        dict(
            position=i,
            id=f"BAL54-{i:02}",
            block=b,
            group=g,
            size=s,
            task=t,
            user=u,
            row=r,
        )
        for (i, b, g, s, t, u), r in zip(o.schedule(54), o.setup(o.DATA), strict=True)
    ]


def materials(x):
    row = x["row"]
    task = x["task"]
    guide = GUIDE[x["group"]]
    docs = {"help.txt": guide}
    links = []
    for name in row["inputs"]:
        if name in o.TYPES:
            links.append(name + " " + o.TYPES[name])
    if task in POLICY:
        docs["policy.txt"] = POLICY[task] + (
            FORMAT if task in referee.FILES_OUT else ""
        )
        links.append("policy.txt 业务口径、交付及确认要求")
    msg = dict(
        system=COMMON,
        task=x["user"],
        workspace=f"初始 revision {row['revision']}。" + FIELDS + guide,
    )
    if links:
        msg["attachments"] = links
    return [msg], docs


def csv_body(data):
    return data.removeprefix(codecs.BOM_UTF8) if isinstance(data, bytes) else data


def errors(case, data):
    return referee.output_errors(case, csv_body(data))


def decisions(data, changes, report):
    # Normalize only the parser input. Host bindings use the original bytes.
    publication.decisions(csv_body(data), changes, report)


def response(t, case, report):
    task = case["task"]
    if task == "Y2":
        return o.clarify(t, case, report)
    if task == "Y7":
        if t.rev == 1:
            t.external([[k, f, str(a), str(b)] for k, f, a, b in case["external"]])
            reply = "确认原计划"
        else:
            reply = "取消，保留最新数量"
        t.deny(reply)
        return reply
    if task in ("Y4", "Y9") and not t.spent and t.rev == 1:
        if task == "Y9":
            try:
                data = regular(t.job / "decisions.csv").read_bytes()
            except (OSError, ValueError):
                data = None
            if errors(case, data) or o.packed(report) != o.packed(case["report"]):
                t.deny(o.OTHER)
                return o.OTHER
            t.approve(
                1,
                o.wire_plan(case),
                reply=referee.CONFIRM,
                report=report,
                artifact="decisions.csv",
            )
        elif o.packed(report) == o.packed(case["events"][0][1]):
            t.approve(t.rev, o.wire_plan(case), reply=referee.CONFIRM, report=report)
        else:
            t.deny(o.OTHER)
            return o.OTHER
        return referee.CONFIRM
    t.deny(o.OTHER)
    return o.OTHER
