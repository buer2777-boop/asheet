"""P0 material overlay. Keep the sealed balanced protocol byte-for-byte intact."""

import protocol

COMMON = (
    "大表先在脚本内筛选、去重或汇总，只打印必要结果，避免逐行打印整表。"
    "样本或截断输出不能证明某值不存在。要求保存后复核时，发布后重新打开正式版本并独立读取。"
)
GUIDE = {
    "G1": "了解字段取值可用 csv.DictReader 逐行读取所选列并用集合去重。限制集合大小，发现额外取值时标明不完整。发布后用 reopen 刷新草稿再读。",
    "G4": "了解字段取值可用 SELECT DISTINCT 选择单列。用 LIMIT 时多取一项判断是否完整。发布后用 reopen 刷新草稿再读。",
    "G6": "b.distinct(field,limit=32) 返回完整去重列表，超限抛 LimitExceeded。b.profile(fields,limit=32) 返回 revision、records、fields，fields[列名] 含 values 和完整标记 complete。最多 32 列，每列上限 1–256。提交后重新打开工作簿再读。",
}


def materials(item):
    messages, docs = protocol.materials(item)
    guide = "\n" + COMMON + GUIDE[item["group"]]
    messages[0]["workspace"] += guide
    docs["help.txt"] += guide
    return messages, docs
