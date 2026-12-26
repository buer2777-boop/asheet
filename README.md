# ASheet

## 项目简介

ASheet 是面向用户和 AI Agent 的本地电子表格引擎。一个 `.asheet` 纯文本文件就能保存字段定义、数据、公式和汇总规则。用户可以直接阅读和编辑文件，程序可以离线复算，Agent 可以只查询任务所需的记录和字段，并在提交前解释修改对结果的影响。

当前版本为 **0.4.0**，提供 Rust 库、命令行工具和潮汐工作台的 TypeScript 适配器。适合订单、销售流水和实验记录等有唯一主键的单表数据。当前范围限于单表 Table 模式，暂不支持逐格公式、多人实时协作或完整的 Excel 兼容。

## 基本功能

| 功能 | 用法 |
| --- | --- |
| 校验与复算 | `validate` 检查数据类型、公式引用和循环依赖。`calculate` 输出明细及汇总，`save-as` 校验复算结果后另存。 |
| 公式与汇总 | 支持四则运算、比较、布尔逻辑、`IF`、`ROUND` 以及 `SUM`、`COUNT`、`AVERAGE`、`MIN`、`MAX`。 |
| 局部查询 | `describe` 查看结构和汇总，`read` 按主键定位，`find` 按条件筛选。可指定返回字段并分页。 |
| 预览与解释 | `preview` 试算一批修改，列出输入、计算列和汇总的变化。`explain` 展开公式及其输入。 |
| 版本管理 | `import` 创建受控工作簿，`commit` 提交预览，`history` 查询历史，`revert` 预览撤销。可导出指定版本。 |
| CSV 交换 | `import-csv` 按 JSON 描述导入。`export --csv` 可选输出计算列和转义可能被办公软件识别为公式的文本。 |

## 快速开始

在 Windows x64 上解压便携包，在解压目录打开 PowerShell。运行时无需安装 Rust、Python、Node.js 或 SQLite。若从源码开始，先按[构建与验证](#构建与验证)生成便携包，再进入 `dist/asheet-win-x64`。

```powershell
.\asheet.exe validate .\sales.asheet
.\asheet.exe calculate .\sales.asheet
.\m2-smoke.ps1
```

[销售样例](examples/sales.asheet) 的 `summary.total_revenue` 应为字符串 `"20000.00"`。第三条命令查找产品 B，预览销量更正，解释收入变化并复查原表。

| 项目 | 原值 | 预览值 | 变化 |
| --- | ---: | ---: | ---: |
| 产品 B（主键 `002`）销量 | 200 件 | 180 件 | −20 件 |
| 产品 B 收入 | 6,000.00 元 | 5,400.00 元 | −600.00 元 |
| 总收入 | 20,000.00 元 | 19,400.00 元 | −600.00 元 |

### 提交与撤销

运行 `.\m3-smoke.ps1` 可在临时数据库中完成导入、提交、重试、撤销和历史导出。第 1 版总收入为 20,000.00 元，第 2 版为 19,400.00 元。提交反向预览后，第 3 版恢复为 20,000.00 元，仍可导出第 2 版。

要保留工作簿，使用一个尚未占用的名称执行以下命令。

```powershell
.\asheet.exe import .\sales.asheet --book sales-demo
.\asheet.exe describe sales-demo
.\asheet.exe export sales-demo .\sales-copy.asheet --revision 1
```

默认数据库位于 `%LOCALAPPDATA%\ASheet\books.sqlite3`，可通过 `ASHEET_HOME` 指定数据目录。导入后工作簿独立于源文件。导出会替换同名目标文件。具体请求见[受控工作簿协议](specs/m3.md)。

## 连续请求（当前源码构建）

从仓库根目录运行 `cargo build --release --locked`，再用 PowerShell 将多条 JSON 请求交给同一进程。

```powershell
@('{"op":"describe"}','{"op":"read","key":"002","fields":["revenue"]}') |
    .\target\release\asheet.exe session .\examples\sales.asheet
```

有文件参数时固定启动快照，文件变化后需重开。省略文件参数时使用受控工作簿，每条请求带 book，支持提交和冲突检测。详见[会话协议](specs/m2.md#常驻-cli)和[优化复测](benchmarks/v1/OPTIMIZATION.md)。

## 基准测试结果（优化前）

以下为 ASheet 0.4.0 在 Windows 11 x64 上的实测记录。各列采用不同的计时范围，单位为毫秒。中位数和 P95 分别列在斜线两侧。

| 销售记录数 | 内存解析与全量复算 | 常驻会话预览 1 行 | 常驻会话预览 10 行 | CLI 五项任务合计中位数 |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 0.178 / 0.220 | 0.013 / 0.021 | 0.061 / 0.072 | 120.72 |
| 10,000 | 15.388 / 16.311 | 0.417 / 0.554 | 0.478 / 0.578 | 274.04 |
| 100,000 | 162.966 / 169.065 | 4.029 / 4.516 | 4.243 / 4.609 | 1,735.37 |

- **全量复算**从内存中的文件字节开始，包含解析、校验和构造计算结果。每组取 15 次热运行。10 万行样本为 3,056,476 字节，进程峰值工作集约 105.1 MiB。[原始数据](benchmarks/m4/formats.json)
- **常驻会话**复用已初始化的 Rust `Session`，每组预热 3 次后测量 30 次。将选中记录的销量从 200 件改为 180 件，按单价 30.00 元核对行收入、总额和重算次数。[测试设计与复现](benchmarks/README.md#常驻会话预览)
- **CLI 回放**每组运行 3 次，每轮依次查找、更正、解释、批量修改和处理版本冲突，共 10 次工具调用。计时包含进程启动和事务提交，排除首次导入和最终复查。三种规模共 45 项 ASheet 任务均完成。[原始数据](benchmarks/m4/workflows.json)

在断网的 Windows 11 虚拟机中，三行样例首次启动并复算耗时 668.43 毫秒，随后 15 次独立进程的中位数为 10.58 毫秒，P95 为 16.79 毫秒。计时含读取输出和 JSON 解码。[虚拟机记录](benchmarks/windows-m4peak.json)

更多结果见[基准测试设计](benchmarks/README.md)和[格式、任务回放与交互记录](benchmarks/m4/README.md)。

## 技术方案

1. **文件格式**。UTF-8 文本按 `@schema`、`@data`、`@formula` 和 `@summary` 分段。输入记录采用 CSV，公式按字段名引用。计算值由输入和规则复算，字符串主键保留前导零。[文件规范](specs/asheet-0.2.md)
2. **十进制计算**。Rust 引擎使用 `decimal-v1`，四则运算节点按 34 位有效数字舍入，中点取偶。整数和定点运算优先使用快速路径，必要时回退到大整数运算。JSON 中的精确数值以字符串传递。[数值规范](specs/decimal-v1.md)
3. **增量重算**。会话建立主键索引、公式依赖图和基线缓存。预览只重算受影响行中的相关公式。为保持与全量计算一致，受影响的汇总按原记录顺序扫描相关列。Rust 调用方可以复用会话，CLI 每次调用重新建立基线。[文件请求协议](specs/m2.md)
4. **事务与恢复**。内置 SQLite 在同一事务中保存完整输入快照、变更记录和回执。提交时校验基础版本和原值，旧版本请求需重新读取和预览。同一调用者以相同请求编号和内容重试可取回原回执。存储用量随表大小和版本数增加。[版本与事务协议](specs/m3.md)
5. **桌面集成**。潮汐适配器在 Electron 主进程中调用引擎，使用 `head` 检查最新版本，使用 `receipt` 核实提交结果。销售收入卡片按已提交版本显示总额，用户可展开查看变化依据。[接入协议](specs/m4.md) · [TypeScript SDK](adapters/tide/README.md)

## 构建与验证

Windows x64 构建需要 Rust stable、MSVC x64、Windows SDK 和 PowerShell 7。发布模式的十万组十进制独立对照需要 Python 3。首次构建需下载锁文件指定的依赖，缓存完成后可给 Cargo 命令加上 `--offline`。

```powershell
cargo build --locked --release
cargo test --locked --release
cargo fmt --all -- --check
cargo clippy --locked --all-targets -- -D warnings
.\scripts\package.ps1
.\scripts\smoke.ps1 -Folder .\dist\asheet-win-x64
.\scripts\m2-smoke.ps1 -Folder .\dist\asheet-win-x64
.\scripts\m3-smoke.ps1 -Folder .\dist\asheet-win-x64
```

打包后生成 `dist/asheet-win-x64.zip`，包含程序、样例、协议文档、验证脚本和依赖许可。测试潮汐适配器需要 Node.js 24。

```powershell
npm ci --prefix adapters/tide
npm test --prefix adapters/tide
```

## 设计文档

[Agent 表格框架](agent-spreadsheet-framework.md) · [ASheet 技术设计](asheet-technical-design-v1.md) · [数值计算核心实施方案](asheet-numeric-engine-v1.md)
