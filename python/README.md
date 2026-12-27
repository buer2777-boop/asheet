# ASheet Python 封装 · B2-2

按 [B2 接口冻结稿](https://github.com/buer2777-boop/asheet/blob/v0.5.0/benchmarks/v1/B2-PYTHON-API.md) 实现普通本地模式。需要 Python 3.11+ 和支持受控工作簿的 `asheet session`。只用标准库。在仓库根目录运行以下 PowerShell 命令，示例使用独立数据目录。

```powershell
cargo build --release
$env:PYTHONPATH = (Resolve-Path python).Path
$env:ASHEET_CLI = (Resolve-Path target/release/asheet.exe).Path
$env:ASHEET_HOME = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
& $env:ASHEET_CLI import examples/sales.asheet --book demo
```

```python
import asheet

with asheet.open("demo") as b:
    row = b.get("002", fields=["quantity"])
    b.set("002", quantity=row["quantity"] - 1)
    p = b.preview()
    print(p.count, p.summaries["total_revenue"])
    b.cancel(p)
```

### 先了解字段取值

需要带有 [P0 只读接口](../specs/p0-field-discovery.md) 的引擎。若本机保留了历史评测二进制，请在单独目录构建，并将 `ASHEET_CLI` 指向新文件。可在 `b.info()["operations"]` 中检查引擎支持的操作。

```python
with asheet.open("demo") as b:
    print(b.distinct("product"))
    p = b.profile(fields=["product", "price"], limit=2)
    for name, column in p["fields"].items():
        print(name, column["values"], "完整" if column["complete"] else "部分取值")
```

- `distinct` 返回全部不同值，超限抛出 `asheet.LimitExceeded`。`profile` 一次查询 1 至 32 个列名，返回修订号、记录数和每列的取值与完整性。两者按值首次出现的顺序返回，每列默认 32 个值，允许 1 至 256。响应超过字节预算时可减少字段数或降低概况上限。
- 两个方法读取当前绑定的正式版本。未提交草稿不影响结果。不要用不完整的取值排除候选项。需要处理高基数列的全部值时，用 `b.scan(fields=[...])` 在本地逐行处理，只打印所需结论。

- `open` 只接受工作簿名。未设置 `ASHEET_CLI` 时从 PATH 查找 asheet。每个 Book 独占本地进程，按顺序使用，单次管道收发超时 30 秒。退出 with 时释放进程，未提交的修改丢弃。请仅在已获授权的本地环境中调用 `b.commit(p)`。
- `info()["summaries"]` 给出当前固定版本的值，`summary_formulas` 通过原生 explain 取得。输入字段按声明解码，公式列按 M3 的布尔或数值类型返回 bool 或 Decimal。日期使用 ISO 字符串。explain 和 history 保留原生字典。只有名为 total 的汇总可用 `p.total` 和 `p.delta`。
- 读取和历史每页最多 100 项。get_many 每次按不同主键逐个 read。最近 1,000 行已读字段可用于补全 expect。独立试算用完请调用 `b.cancel(p)`，下一次试算也会清理已释放对象的凭证。相同变更可能共享原生凭证，显式撤销凭证会使所有对应预览失效。
- 提交前记录 `b.last_request_id`。断线后仅用原编号查回执并核对历史。恢复成功时 `receipt.revision` 是提交版本，`receipt.latest_revision` 是恢复时看到的最新版本。遇到 CommitUnknown 时该句柄暂停写入，请用异常的 request_id 查证，不能凭回执缺失重发。版本冲突后由调用者决定是否丢弃草稿并刷新。
- 开启 Python 日志记录器 `asheet.session` 的 DEBUG 级别可以查看逐请求序号、来源、耗时起止、字节数和错误码。默认不打印请求。此日志供本地调试。

## 本地验证

```powershell
$env:PYTHONPATH = (Resolve-Path python).Path
python -W error::ResourceWarning -m unittest discover -s python/tests -v
```

测试在临时 ASHEET_HOME 中通过真实 CLI 导入合成小表，断线、超时、过期和异常回包由测试注入。未设置 ASHEET_CLI 时测试使用仓库 target/release 下的可执行文件。

## 受控接入

[B2-3 宿主](https://github.com/buer2777-boop/asheet/blob/v0.5.0/benchmarks/v1/b2/README.md) 负责受控通道、授权、预算、产物留存和三级审计。宿主在隔离运行时中替换本地会话，提供内部 `request(request, *, reason)` 与 `close()`，校验原生请求，禁止沙箱调用本地启动路径。普通本地入口沿用操作系统身份，不能用作评测权限边界。
