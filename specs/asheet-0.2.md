# ASheet 0.2 · M0 / M1 约定

完整样例见 [sales.asheet](../examples/sales.asheet)，对应 [calculate 输出](../tests/sales.json)。金额单位为人民币元。首行到末行按下列顺序编排。UTF-8 无 BOM，接受 LF 或 CRLF，统一输出 LF，含引号内换行。段外无空行和注释。

| 声明 | 规则 |
|---|---|
| @version 0.2 | 固定版本 |
| @calculation decimal-v1 | 见 [数值规范](decimal-v1.md) |
| @sheet 名称 | 每文件单表 |
| @mode table | 仅 Table |
| @schema | 每行 名称:类型，可追加 :primary，恰好一个非空唯一主键 |
| @data | 零条或更多无表头 CSV 记录，按输入字段顺序 |
| @formula | 可省略，每行 名称 = 算术表达式 |
| @summary | 可省略，每行 名称 = SUM(字段) |

名称区分大小写，支持英文字母、汉字 U+3400 至 U+9FFF、下划线和非首位阿拉伯数字，不能与函数名冲突。输入、计算和汇总名称共用命名空间。引用按名称绑定，允许前向引用。括号、一元正负、乘除、加减按优先级解析，同级二元左结合。计算列不引用汇总。禁止脚本和隐式类型转换。

CSV 字段含逗号、双引号或换行时加双引号，内嵌引号写两次。首字段以 @ 开头必须加引号。未引用空字段代表缺失，双引号空串代表空文本。等号开头的输入是原文。string 保留前导零和空白，boolean 仅接受 true 或 false，date 采用有效公历 YYYY-MM-DD，年份 0001 至 9999。integer 与 decimal(p,s) 见数值规范。记录、声明顺序稳定，导出不写派生值。

## 命令协议

成功退出码 0，stdout 一条 JSON。失败退出码 1，stderr 一条 JSON，无部分结果。validate 检查输入、公式语法、类型、绑定和环，不执行运算。calculate 另做全量重算，输出 sheet、rows、summary。缺失为 null，布尔值为 JSON 布尔，日期与精确数字为字符串。save-as 输入文件 目标文件 会替换已有目标，先计算，向目标同目录写临时文件，刷新关闭、重读校验和复算一致后原子替换。

文件诊断含 code、reason、section、line、column、record、field。行列从 1 起按 Unicode 字符计，record 为逻辑记录序号，0 表示不适用。计算失败附 key。CLI 直接返回具体错误码。后续工作簿协议可封装为 CALCULATION_ERROR。

| 类别 | 错误码 |
|---|---|
| 入口与保存 | USAGE、IO_ERROR、VERIFY_FAILED |
| 编码与结构 | INVALID_UTF8、UNSUPPORTED_VERSION、UNSUPPORTED_CALCULATION、UNSUPPORTED_MODE、INVALID_SECTION、INVALID_SCHEMA |
| 字段与记录 | INVALID_NAME、DUPLICATE_NAME、INVALID_KEY、DUPLICATE_KEY、INVALID_CSV、COLUMN_COUNT、INVALID_VALUE |
| 编译与执行 | INVALID_FORMULA、UNKNOWN_FUNCTION、INVALID_REFERENCE、CYCLE、TYPE_ERROR、MISSING 及数值规范中的错误 |
| 资源 | LIMIT_EXCEEDED |

原型上限为文件 32 MiB，字段与规则共 512 个，表达式 8192 字节、递归深度 64，输入加计算列 200 万格，计算 1000 万步，行 JSON 合计 64 MiB。输入解析与计算结果驻留内存。普通 CSV 交换、局部更新和版本事务留给后续里程碑。
