# 字段枚举与数据概况

只需了解字段取值时，使用以下只读接口可避免在模型上下文中反复传递整张表。

## 接口契约

M2 文件会话与 M3 受控版本共用两种只读请求。示例省略可选的 book、revision 和 maxBytes，M3 需指定 book。Python 绑定打开时的正式修订，忽略未提交草稿。

```json
{"op":"distinct","field":"region","limit":32}
{"op":"profile","fields":["region","channel"],"limit":32}
```

- `b.distinct("region", limit=32)` 返回去重列表。原生结果在会话标识和 revision 外含 records、values。发现第 limit+1 个不同值就返回 LIMIT_EXCEEDED，Python 抛出 LimitExceeded。不会静默漏值。
- `b.profile(fields=["region","channel"], limit=32)` 及原生 profile 返回 revision、records、fields。fields 按字段名索引，每列含 values 和 complete。complete 为 false 表示实际不同值超过上限，禁止据此断言未列出的值不存在。完整列的不同值数等于列表长度。原生响应还带原有会话标识。
- 每列按首次出现顺序，缺失值记为一个 null，保留空字符串、布尔值、前导零以及精确数值。支持主键、普通列、行公式，不支持汇总名。原生使用与 read 一致的 JSON，Python 复用字段类型解码。例子中的取值只作说明。

```json
{"revision":1,"records":10000,"fields":{"region":{"values":["东","西"],"complete":false},"channel":{"values":["门店","网店"],"complete":true}}}
```

上例使用 limit=2。每次请求显式选择 1 至 32 个不同字段，每列 limit 为 1 至 256，默认为 32。空列表、重复字段和错误参数拒绝。只允许有明细权限的调用方读取和发现新操作。沿用版本冲突、请求和响应字节限制，超出字节预算返回错误，不切断字符串。高基数需要全部值时，可选列扫描并在脚本内处理。

## 实现和成本

1. Session 校验操作及参数，Storage 将两项操作路由至已有只读版本路径。每列维护有界去重集合及按出现顺序排列的列表，超限即可停止该列，避免传送全表。最坏处理行数乘选列数个单元格，保留的不同值个数不超过字段数乘 limit，另按序列化字节预算控制长文本。无新增持久化、索引、后台缓存和写权限。
2. Python Book 只发一个原生请求，不隐式全表扫描。校验响应的修订、计数、字段集合、值类型与完整性标记。版本不匹配的旧引擎应明确报错。
