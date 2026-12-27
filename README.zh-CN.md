# ASheet v0.5.0

[English](README.md) · **简体中文**

**面向 AI Agent 的电子表格引擎**

ASheet 把数据、字段和公式保存在一个可直接编辑的 `.asheet` 文件里。Agent 可以按主键和字段取数，在本地计算汇总，修改前只查看受影响的结果。这样，Agent 可以只把完成任务所需的数据传给模型。

## 为 Agent 快速安装

新命令需要从 `main` 分支安装。[v0.5.0 便携包](https://github.com/buer2777-boop/asheet/releases/tag/v0.5.0) 尚未包含这些命令。准备好稳定版 Rust、本机编译工具链和仓库访问权限后，执行一次以下命令。已有本地源码时，也可以在仓库根目录运行 `cargo install --path . --locked --bin asheet`。

```sh
cargo install --git https://github.com/buer2777-boop/asheet.git --branch main --locked --bin asheet
asheet version --json
```

确认返回的 `cli` 包含 `convert-v1`。进入 Agent 工作的项目根目录，按需执行下表中的一条命令。确保 Agent 能从 PATH 找到 `asheet`，然后开启新会话。

|Agent|安装命令|项目内的技能文件|
|---|---|---|
|[Codex](https://developers.openai.com/codex/skills/)|`asheet agent install codex`|`.agents/skills/asheet/SKILL.md`|
|[Claude Code](https://code.claude.com/docs/en/skills)|`asheet agent install claude`|`.claude/skills/asheet/SKILL.md`|
|[OpenCode](https://opencode.ai/docs/skills/)|`asheet agent install opencode`|`.opencode/skills/asheet/SKILL.md`|

安装命令仅在当前项目写入一份[技能说明](scripts/skills/asheet/SKILL.md)，返回 `installed` 或 `unchanged`。已有内容不同则返回 `SKILL_CONFLICT` 并保留原文件。其他 Agent 可直接调用 CLI。

## 转换表格

[Rust 转换脚本](scripts/convert.rs) 支持 UTF-8 CSV、XLSX 和 ASheet 三种格式之间的六个转换方向。本地运行，无需 Excel 或 Python。每次转换需指定尚不存在的目标文件。

```sh
asheet convert orders.csv orders.asheet --key id
asheet convert orders.asheet review.xlsx --results
asheet convert source.xlsx sales.csv --sheet Sales --safe
```

Agent 可以向 `asheet convert --json` 的标准输入写入一个对象，然后关闭输入流。

```json
{"input":"orders.xlsx","sheet":"Orders","output":"orders.asheet","key":"id"}
```

成功时从标准输出读取 JSON 回执，检查 `losses`。失败时退出码非零，从标准错误读取 JSON。遇到 `SHEET_REQUIRED` 时从 `sheets` 选表，遇到 `OUTPUT_EXISTS` 时改用新路径。

- 导入 ASheet 需要不重复的合法表头，例如 `product_id`，不能有空格。各列默认按字符串导入。省略 `key` 会自动生成主键，也可用 `"schema":"examples/sales-schema.json"` 替代 `key`，按[字段定义](examples/sales-schema.json)指定类型。
- 将 `results` 设为 true 可导出 ASheet 计算列的值。公式、汇总和样式不随表格转移。XLSX 按文本写入以保留编号，空单元格与空字符串可能合并。向电子表格软件提供 CSV 时，可用 `safe` 为疑似公式的字符串加单引号前缀。
- XLSX 读取单张表的存储值，多表时用 `sheet` 指定。遇到公式或错误单元格会停止并报告位置，可改用仅含值的副本。输入上限为 32 MiB，XLSX 声明解压大小上限为 128 MiB，表格最多 200 万个单元格。ASheet 自身格式限制仍适用。

## ASheet v0.5.0 正式基准测试

2026-12-27，`gpt-6.1-terra`（medium）分别用三组工具完成相同的 6 道办公题。**本轮 18 项均首次通过。ASheet 的模型请求次数、总 Token 和累计耗时均为三组最低。**

|方案|首次通过|严格通过|模型请求|输入 Token|输出 Token|总 Token|耗时（秒）|
|---|---:|---:|---:|---:|---:|---:|---:|
|ASheet|6/6|6/6|17|130,501|2,496|132,997|211.66|
|CSV + Python|6/6|6/6|22|167,730|3,989|171,719|305.57|
|SQLite + SQL|6/6|6/6|22|163,606|2,960|166,566|307.85|

本轮 ASheet 比 CSV 少用 22.5% 的总 Token，比 SQLite 少用 20.2%。输入包含缓存，耗时包含模型等待和工具执行。

### ASheet v0.4.0 与 v0.5.0 对比

箭头从 v0.4.0 基线指向现定为 v0.5.0 的[字段探查优化版](https://github.com/buer2777-boop/asheet/commit/bcaf9c5)。第二轮测试时尚未更新版本字段，所以两个程序都显示 0.4.0。两轮引擎文件的 SHA-256 前缀分别为 `d7e641acd1dd` 和 `aca1ea5b1933`。每组按全部六题统计，包含失败试次的消耗。

|方案|首次通过数|严格通过数|模型请求|总 Token|耗时（秒）|
|---|---:|---:|---:|---:|---:|
|ASheet|6 → 6|6 → 6|16 → 17|190,453 → 132,997|255.90 → 211.66|
|CSV + Python|4 → 6|5 → 6|25 → 22|191,594 → 171,719|328.24 → 305.57|
|SQLite + SQL|4 → 6|5 → 6|19 → 22|164,515 → 166,566|211.97 → 307.85|

ASheet 多发了 1 次模型请求，总 Token 减少 **30.2%**，耗时减少 **17.3%**。第 12 项中，模型用两次 `profile()` 查询地区、批次和渠道的实际取值，避免打印整表。该题从 70,867 降至 23,713 Token，占 ASheet 净节省量的 82.1%。

两轮使用相同模型、题序和预算。优化后的引擎新增 `distinct()` 和 `profile()`，同时更新了三组工具说明。每组每题只运行一次，无法单独归因于某个接口，也无法据此推断引擎性能或稳定胜率。

[优化版正式报告](https://github.com/buer2777-boop/asheet/blob/v0.5.0/benchmarks/v1/next/balanced/reports/p0-18/RESULTS.md) · [逐题对比 CSV](https://github.com/buer2777-boop/asheet/blob/v0.5.0/benchmarks/v1/next/balanced/reports/p0-18/comparison.csv) · [基线正式报告](https://github.com/buer2777-boop/asheet/blob/v0.5.0/benchmarks/v1/next/balanced/reports/18/RESULTS.md) · [基线第 12 项分析](https://github.com/buer2777-boop/asheet/blob/v0.5.0/benchmarks/v1/next/balanced/reports/18/X2.md) · [题单](https://github.com/buer2777-boop/asheet/blob/v0.5.0/benchmarks/v1/next/plan-18.csv) · [评测协议](https://github.com/buer2777-boop/asheet/blob/v0.5.0/benchmarks/v1/next/balanced/README.md)

[字段探查技术方案](specs/p0-field-discovery.md) · [离线验证](https://github.com/buer2777-boop/asheet/blob/v0.5.0/specs/p0-field-discovery-validation.md) · [Python 接口示例](python/README.md)

## ASheet 文件示例

下面是完整的 [sales.asheet](examples/sales.asheet)。`@schema` 定义字段和主键，`@data` 存放 CSV 记录，最后两段分别定义每行收入和整表总收入。

```text
@version 0.2
@calculation decimal-v1
@sheet sales
@mode table
@schema
id:string:primary
product:string
quantity:integer
price:decimal(18,2)
@data
001,产品 A,100,20.00
002,产品 B,200,30.00
003,产品 C,300,40.00
@formula
revenue = quantity * price
@summary
total_revenue = SUM(revenue)
```

引擎根据输入复算收入。主键是字符串，因此 `002` 会保留前导零。

| 编号 | 产品 | 销量（件） | 单价（元） | 收入（元） |
| --- | --- | ---: | ---: | ---: |
| 001 | 产品 A | 100 | 20.00 | 2,000.00 |
| 002 | 产品 B | 200 | 30.00 | 6,000.00 |
| 003 | 产品 C | 300 | 40.00 | 12,000.00 |
| | **合计** | | | **20,000.00** |

## 快速开始

### 使用 Windows x64 便携包

下载并解压 [asheet-win-x64.zip](https://github.com/buer2777-boop/asheet/releases/download/v0.5.0/asheet-win-x64.zip)，在包含 `asheet.exe` 的目录打开 PowerShell。运行引擎无需另装 Rust、Python、Node.js 或 SQLite。

```powershell
.\asheet.exe validate .\sales.asheet
.\asheet.exe calculate .\sales.asheet
```

### 从源码运行

在仓库根目录执行以下命令。Windows x64 构建需要 Rust stable、MSVC x64、Windows SDK 和 PowerShell 7。

```powershell
cargo build --release --locked
.\target\release\asheet.exe validate .\examples\sales.asheet
.\target\release\asheet.exe calculate .\examples\sales.asheet
```

两种方式的计算结果都应包含 `"summary":{"total_revenue":"20000.00"}`。JSON 中的精确数值以字符串传递，以免调用方在解析时丢失精度。

### 可选验证：预览修改并检查原文件

在 Windows 便携包目录运行以下脚本，验证 Agent 能否在保存前查看修改影响。

```powershell
.\m2-smoke.ps1
```

脚本将产品 B 的销量从 200 件试改为 180 件。单价为 30 元，预览中该行收入从 6,000.00 元降至 5,400.00 元，整表总收入从 20,000.00 元降至 19,400.00 元。脚本随后重读原始行并校验文件哈希。输出中的 `"sourceUnchanged": true` 表示原文件未改动。

[文件格式](specs/asheet-0.2.md) · [Agent 请求协议](specs/m2.md) · [提交与撤销](specs/m3.md) · [十进制计算](specs/decimal-v1.md) · [潮汐协议](specs/m4.md) · [潮汐适配器](adapters/tide/README.md) · [Python 接入](python/README.md)

## 许可

仓库目前未声明 ASheet 主项目的开源许可证。便携包中的第三方依赖许可仅适用于相应依赖。
