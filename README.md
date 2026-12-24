# ASheet

ASheet 是面向用户和 AI Agent 的轻量电子表格项目。设计目标是让人能直接阅读纯文本表格，让程序能在本地离线复算，让 Agent 只读取任务所需的记录和字段就能解释一次修改的影响。

**当前进度**　M3（0.3.0）已通过离线验收。支持单表读写、查询、增量重算、解释、预览、事务提交、历史、撤销和 CSV 交换。SQLite 已编入程序。

## 运行 Windows x64 便携版

在解压目录打开 PowerShell。前两条命令只读，第三条会替换同名目标文件。

```powershell
.\asheet.exe validate .\sales.asheet
.\asheet.exe calculate .\sales.asheet
.\asheet.exe save-as .\sales.asheet .\copy.asheet
```

复算的 `summary.total_revenue` 应为 `"20000.00"`。详见 [文件及错误码规范](specs/asheet-0.2.md)、[数值规范](specs/decimal-v1.md) 和 [基准记录](benchmarks/README.md)。

## 预览一次更正

从发行目录运行示例。脚本动态读取版本，定位产品 B，试算并解释总额变化，然后核对原始文件。

```powershell
.\asheet.exe describe .\sales.asheet
.\m2-smoke.ps1
```

详见 [M2 请求协议](specs/m2.md) 与 [虚拟机实测结果](benchmarks/windows-m2.json)。CLI 每次加载时先计算基线，Rust 调用方可复用同一个 Session。预览只重算受影响的行内公式和汇总。汇总仍顺序扫描相关列。

## 受控工作簿与撤销

从发行目录运行 `.\m3-smoke.ps1` 可在独立临时目录执行完整演示。若要保留工作簿，请使用以下命令导入并查看。

```powershell
.\asheet.exe import .\sales.asheet --book sales-demo
.\asheet.exe describe sales-demo
.\asheet.exe export sales-demo .\sales-copy.asheet --revision 1
```

默认数据库在 %LOCALAPPDATA%\ASheet\books.sqlite3。每次提交保存完整输入快照。受控工作簿与源文件独立，导入后更改原文件不会自动生效。详见 [M3 协议与操作示例](specs/m3.md) 和 [Windows 11 断网验收结果](benchmarks/windows-m3.json)。

## 构建与验证

使用 Rust stable、MSVC x64 和 Windows SDK。发布模式的十万组独立对照需要 Python 3，发行程序无此依赖。首次构建需下载 Cargo.lock 中的依赖，缓存完成后可追加 `--offline`。

```powershell
cargo test --locked
cargo test --locked --release
cargo clippy --locked --all-targets -- -D warnings
cargo build --locked --release
.\scripts\package.ps1
.\scripts\smoke.ps1 -Folder .\dist\asheet-win-x64
.\scripts\m2-smoke.ps1 -Folder .\dist\asheet-win-x64
.\scripts\m3-smoke.ps1 -Folder .\dist\asheet-win-x64
```

M1 便携包已通过 [Windows 11 x64 虚拟机离线验收](benchmarks/windows-vm.json)。复验时，在未安装开发工具的断网虚拟机中以普通账号运行解压目录中的 `smoke.ps1`。该脚本在当前进程清空 PATH，检查样例复算、中文路径另存、重开结果与原件哈希，随后恢复 PATH。

## 一次销量更正

产品 B（编号 `002`）的实际销量是 180 件，表中误记为 200 件。按每件 30.00 元计算，Agent 应在保存前展示以下变化。

| 项目 | 原值 | 预览值 | 变化 |
| --- | ---: | ---: | ---: |
| 销量（件） | 200 | 180 | −20 |
| 产品 B 收入（元） | 6,000.00 | 5,400.00 | −600.00 |
| 总收入（元） | 20,000.00 | 19,400.00 | −600.00 |

预览期间原表保持不变。受控模式下，确认后提交得到第 2 版，再预览反向变化并确认撤销得到第 3 版。第 2 版仍可导出复算。

## 阅读指南

| 文档 | 适合了解 |
| --- | --- |
| [技术框架 v0.3](./agent-spreadsheet-framework.md) | 为什么选择纯文本表格，如何限制 Agent 读取的数据量 |
| [技术方案 v1.1](./asheet-technical-design-v1.md) | 文件格式、公式、查询与写入协议，以及原型验收流程 |
| [数值计算核心实施方案 v1.0](./asheet-numeric-engine-v1.md) | 十进制数值存储、精度与舍入规则，以及如何验证优化结果 |

## 首版范围

- **表格格式**　文件格式草案 0.2 采用单表 Table 模式，用 CSV 保存输入记录，按字段声明类型、计算列和汇总规则。
- **本地计算**　Rust 库和命令行工具共用 `decimal-v1` 数值规则。
- **应用接入**　已提供 JSON 查询、解释、预览、提交与撤销。后续由 TypeScript 适配层接入潮汐。

首版面向订单、销售流水和实验记录。需要逐格公式的 Grid 模式、多人实时协作和完整 Excel 兼容性暂不在首版范围内。
