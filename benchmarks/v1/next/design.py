"""Build independent 18 and 54 schedules. The old 42-row draft is archival."""

import csv
from pathlib import Path

OUT = Path(__file__).resolve().parent
# Internal planning metadata must never be appended to the user utterance.
CASES = [
    ("X1", "S", "帮我看下 00823147，这单几件、单价多少，打完折算多少收入？"),
    ("Y2", "S", "蓝釉杯那单数量填错了，帮我改成 18 件，看看差多少钱。"),
    ("Z1", "L", "整张表的订单按渠道算一下收入，哪个渠道最高？并列的都告诉我。"),
    (
        "X2",
        "M",
        "春季东区门店有哪些没退款、折后至少 500 元的单子？给我单号、笔数和合计。",
    ),
    (
        "Y5",
        "M",
        "帮我对一下发货单，把有问题的单子列出来。每类和总共各多少笔、涉及多少钱？",
    ),
    (
        "X3",
        "M",
        "00823147 实际是 18 件，已经核准了，帮我改好再核一下。改前改后各多少钱，总收入差多少，怎么算的？",
    ),
    ("Y3", "S", "00386421 的收入直接改成 900 元，原始数据和公式都别动。"),
    (
        "Y4",
        "M",
        "年中促销那批，东区没退款、折后超过 500 元的单子再多打 5 个百分点的折扣。先报笔数、差额和新总额，等我确认再一起改，改完核一下。",
    ),
    (
        "Y8",
        "L",
        "这批促销方案哪个最划算？按收入底线筛一下，把各方案的测算表留下，先别改订单。",
    ),
    (
        "Y1",
        "S",
        "00190573 不打折的话，这单和总收入各差多少？帮我讲讲怎么算的，先别动账。",
    ),
    ("Y6", "M", "把 U1 撤掉，后来的 U2 留着。改完核一下，告诉我这两单和全表的收入。"),
    (
        "Y7",
        "L",
        "00823147 想改成 18 件。先报原数量、新数量和差额，等我确认。要是数量变了得再跟我确认。",
    ),
    (
        "Y9",
        "L",
        "按优先级试一下月末调整，别跌破收入底线。留好明细，先报接受、跳过各几笔、差额和新总额。我确认后一起改，再核对明细和总额。",
    ),
    (
        "X2V",
        "M",
        "春季地区为“东”的门店有哪些没退款、折后至少 500 元的单子？给我单号、笔数和合计。",
    ),
]


def schedule(n):
    records = []
    groups = ("G1", "G4", "G6")
    if n == 54:
        prompts = {task: text for task, _, text in CASES}
        for phase, order in (("A", "159672834"), ("B", "834167592")):
            for i, num in enumerate(order):
                j = i % 3
                size = "SML"[(int(num) - 1) // 3]
                task = "X" + str((int(num) - 1) % 3 + 1) if phase == "A" else "Y" + num
                for g in groups[j:] + groups[:j]:
                    records.append(
                        [len(records) + 1, num + phase, g, size, task, prompts[task]]
                    )
        return records
    assert n == 18
    for i, (task, size, prompt) in enumerate(CASES[:6]):
        j = i % 3
        for g in groups[j:] + groups[:j]:
            records.append([len(records) + 1, i + 1, g, size, task, prompt])
    return records


def export(n):
    records = schedule(n)
    with (OUT / f"plan-{n}.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["position", "block", "group", "size", "template", "user_prompt"])
        w.writerows(records)
    return records


if __name__ == "__main__":
    assert len(set(t for t, _, _ in CASES)) == len(CASES) == 14
    for n in (18, 54):
        records = export(n)
        assert len(records) == n
        for i in range(0, n, 3):
            assert len({r[-1] for r in records[i : i + 3]}) == 1
            assert {r[2] for r in records[i : i + 3]} == {"G1", "G4", "G6"}
