# ASheet 轻量 Python 封装 · B2-1 接口设计

**设计冻结稿，尚未实现。** 供封装、宿主及审计实现者使用。适用 [B2 的 G6](TRIALS-54-B2.md)，下文示例为调用约定。底层沿用 [M2 查询与分页](../../specs/m2.md)和 [M3 受控工作簿](../../specs/m3.md)。第一版只支持受控工作簿，Python 标准库实现，不引入 Rust 语言绑定。

## 1. 两个入口，一个引擎

简单任务可直接发受控 CLI 请求。脚本可导入 `asheet`。二者使用相同调用者、权限、工作簿和正式修订。Agent 自行选用或混用。封装只负责传输、类型、分页、暂存和回执，不负责筛选业务目标、寻找最优方案、重算收入或替用户确认。禁止在库里预置题号、数据或业务解法。

|运行环境|连接与生命周期|权限边界|
|---|---|---|
|普通本地|open 启动一个 asheet session，使用标准输入输出，逐行 UTF-8 JSON，同步一问一答。close 关闭输入、等待退出并回收进程|沿用本地身份，程序自行负责取得用户授权|
|B2 评测|沙箱只得到宿主提供的本题专用双向通道。宿主懒启动常驻进程，与直接 CLI 工具共用，跨脚本保留到本题结束或强制重开。close 仅释放脚本句柄|宿主逐请求校验身份、工作簿、操作、版本、权限和预算。禁止任意路径、任意命令、直接访问数据库或自行启动 CLI。通道失败即报错，无本地回退|

每个连接仅一个在途请求。读取标准输出时分离诊断流，限制请求与响应各 1 MiB，超时受本题剩余时限约束。脚本异常退出须清理句柄，不能触发发布。宿主在题末销毁进程、私有缓存和未用凭证，不能跨题预热。

## 2. 编程接口

`import asheet` 后调用 `asheet.open(name)`，返回支持 with 的 Book。以下 b 代表 Book。所有参数名均为对外约定。第一版不公开任意原始请求或文件路径。

|调用|返回与语义|
|---|---|
|`b.info()`|dict，含 name、revision、字段类型、主键、可写性、公式及汇总定义。来自 describe 和 head。|
|`b.get(key, fields=None)`|按字符串主键读取一行 dict。默认所有可读行字段，指定投影仍含主键。不存在抛 NotFound。|
|`b.get_many(keys, fields=None)`|按输入顺序返回 list，保留重复，缺失位置为 None。空输入返回空列表。仅 NotFound 转 None。首版按不同主键逐一 read，在本次方法内复用重复值，记录实际请求数。|
|`b.find(*, fields=None, where=None, **eq)`|惰性迭代 dict。where 映射与 eq 合并为 AND 等值过滤，重复条件键报错。空条件等同 scan。范围条件由脚本处理。|
|`b.scan(fields=None)`|按工作簿顺序分页遍历快照。使用无条件 find，须在联调验证，若协议不支持则阻断该能力，不偷偷改读内部存储。|
|`b.set(key, **values)`|暂存一个或多个输入字段的新值，返回 None。不写入，get 和 find 仍读取已固定的正式版本。|
|`b.preview(changes=None)`|无参数试算暂存区。有参数按 {主键: {字段: 新值}} 独立试算，不叠加、不改变暂存区。返回 Preview。|
|`b.commit(p, *, request_id=None)`|提交指定预览，返回 Receipt。省略编号时由客户端生成 UUID，在发送前记录。评测时由宿主执行授权检查。|
|`b.cancel(p=None)`|指定 p 时撤销该凭证，保留暂存区。无参仅清空暂存区并使基于该区的预览失效。均不回滚正式版本。|
|`b.refresh(*, discard=False)`|获取最新修订并清空本地读缓存，返回 revision。有未提交草稿时默认拒绝，discard=True 明确丢弃。过期的旧预览不可提交。|
|`b.explain(*, key=None, field=None, summary=None, preview=None, depth=1)`|返回原生解释 dict。行模式提供 key 与 field，汇总模式提供 summary，可选 key。preview 指定试算上下文。|
|`b.history(*, revision=None)`|从指定版本或当前固定版本开始倒序分页迭代历史。|
|`b.revert(revision)`|调用原生 revert，返回反向 Preview。仍需显式 commit，不改写历史。|
|`b.receipt(request_id)`|查询原请求的 Receipt，未找到抛 NotFound，不能据此假定可重发。|
|`b.close()`|幂等释放资源，丢弃未提交草稿，不自动保存。关闭后仅 close 可重复调用。|

### 类型与返回值

- 主键始终为 str，拒绝把整数自动补零。整数用 int，布尔用 bool，缺失用 None，字符串用 str，定点用 Decimal，日期用 ISO 日期字符串。按字段声明解码，不根据外观猜测。拒绝 float、非有限金额及超过字段精度的输入，不隐式舍入。发往协议的数值用规范十进制字符串。主动打印 JSON 时由脚本将金额转成两位小数字符串。
- Preview 为不可变快照，含 book、base_revision、preview_id、expires_at、count、direct、derived、summaries。count 指不同实际变更行数，另列 changed_cells。direct、derived 为全部页的变更，汇总映射按名称给出 before、after、delta。对本题名为 total 的汇总，p.total 是新总额，p.delta 是新减旧。禁止把协议中分页项数 total 当金额。未受影响且可核实的汇总返回原值和零差额，无法核实抛 ProtocolError。
- Receipt 至少含 book、request_id、preview_id、base_revision、revision、committed。来自原生响应或请求中已核实的身份，不能用预计版本代替回执。未拿到可靠回执时不返回成功。
- 查询默认按每页 100 项，最多 1,000 项，沿用 nextCursor 和原查询条件。每页校验版本、游标推进和完整性。试算翻页必须复用同一凭证。不得无提示截断。迭代途中刷新或提交使原迭代器失效。

## 3. 状态与错误处理

1. 打开时固定 revision。读取及暂存均以该版本为准。暂存按 (key, field) 合并，首次取得 expect，后写覆盖新值，改回原值即移除。可复用同版本已读字段，缺失时显式补读并审计。直接改主键、公式或汇总时拒绝。
2. preview 对完整变更集一次请求，逐项传 expect 与 set。不同变更单元格须为 1 至 1,000，空修改报 NoChanges，超过容量报 LimitExceeded，禁止自动拆成多次发布。独立试算之间不累计。重新编辑暂存区后旧草稿预览失效。未采用的独立试算及时 cancel。
3. 有确认要求时，脚本先输出业务摘要和可复验明细，再由 Agent 通过 ask 等待确认。脚本结束后不保留 Python 对象。可将计划存入本题草稿，在下一轮从相同基础版本重新试算，宿主按基础版本及规范化变更集摘要核对授权。凭证有效期沿用 M3 的 900 秒。修改计划或基线变化须重新确认。
4. 提交成功后更新本地修订，清空已提交暂存区，旧缓存与其他预览失效。独立试算提交前若另有未处理暂存区则拒绝。需证明落盘时宿主关闭旧会话并重开，脚本重新读取。refresh 本身不能作为落盘复查证据。
5. 版本冲突原样报告，禁止自动重放或合并。提交后断线先用原 request_id 查 receipt，匹配身份、预览和基础版本，再核对实际版本与历史。不能确认时抛 CommitUnknown 并暂停写入。禁止换编号重发。提交后其他用户又修改时分别报告已提交版本和最新版本。
6. 错误统一继承 ASheetError，提供 code、message、revision、request_id 等可用字段。至少区分 NotFound、InvalidValue、ReadOnly、NoChanges、LimitExceeded、VersionConflict、PreviewExpired、PermissionDenied、CommitUnknown、ProtocolError 和连接超时。错误正文面向脚本，底层诊断供宿主保存。未识别错误保留原代码，不降级为缺失行。

## 4. Agent 速查草案

只向 G6 提供简短速查，初始工具说明目标不超过 800 个 o200k_base Token，实际值冻结前测量。以下为示意，完整规范和裁判规则不注入模型。

```python
import asheet

with asheet.open("orders") as b:
    print(b.info())
    row = b.get(key, fields=["quantity"])
    b.set(key, quantity=row["quantity"] + 1)
    p = b.preview()
    print(p.count, p.delta, p.total)
    b.cancel(p)
```

key 由脚本提供。金额用 Decimal。get_many 缺失为 None，find 仅等值，scan 分页。set 暂存，preview 不发布，preview(变更映射) 独立试算。取得授权后才可 commit(p)。冲突先 refresh 并重新核对。离开 with 不提交。帮助按需加载并计入 Token。

## 5. 接入验收门槛

- 在受控与普通本地模式对同一输入对照直接 CLI，核对字段投影、前导零、精度、空结果、重复主键、缺失、跨页、无变化及超限。确认 scan、汇总值、回执字段可由公开协议获取，缺口登记为待实现，禁止猜值。
- 验证 1,000 次独立试算不串状态、未选凭证清理、一次批量发布、取消、提前发布、过期、断线查回执、冲突和重开。检查脚本异常、越权、超时、伪造回执及绕过封装直接发送请求，权限控制必须在宿主仍然生效。
- 每次内部请求关联模型轮次、脚本调用号、序号、版本、操作、字节数、起止时间、错误、回执与可见范围。一个 get_many 不得记成一个原生批量请求。脚本只返回主动输出，内部日志不回灌上下文。
- 以上为后续阶段验收要求。B2-1 不交付可执行模块，不声称已达到说明长度、性能或安全指标。
