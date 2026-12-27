# ASheet v0.6.1

**English** · [简体中文](README.zh-CN.md)

**ASheet is an independent, token-efficient spreadsheet engine for AI agents.**

Any agent that can run local commands can use the CLI and JSON interface. ASheet filters rows, calculates formulas and previews edits locally so the model only needs the relevant results. Python bindings and project skills are optional.

For example, use `profile` to inspect product names in a sales table, then `find` to retrieve only the quantity and price for one product. When `complete` is `false`, the sample omits some distinct values.

## Current limitations and feedback

Your model may never have seen the `.asheet` format or the ASheet engine during training. Community examples still cover a limited range of tasks, and the full manual is in progress. An agent may guess a command, misread a formula or treat a partial result as complete.

For unfamiliar tasks, ask the agent to check `asheet version --json` and the [request protocol](specs/m2.md) before choosing an operation. Preview changes and verify key results before saving.

If you encounter unexpected behavior or a gap in the documentation, please [open a GitHub issue](https://github.com/buer2777-boop/asheet/issues/new). Include the ASheet version, the task, the smallest steps that reproduce the problem, and what you expected versus what happened. Use fictional data and remove credentials or private details. Agents should draft the report for user approval before posting it.

## Ask your agent to install ASheet

Send this prompt to any agent that can run local commands.

> Install ASheet v0.6.1 for this project from https://github.com/buer2777-boop/asheet/releases/tag/v0.6.1 using the Windows x64 ZIP and its SHA-256 checksum, or build from the tag with Cargo on other platforms. Make `asheet` available to this project. Run `asheet version --json` and verify version 0.6.1 with both `convert-v1` and `agent-install-v2` in `cli`. If you support project skills, run `asheet agent install` from the project root, passing `--skills-dir` for a custom project-relative skills directory if needed. Preserve local edits and report the installation path and verification result.

The portable ZIP includes the [skill file](scripts/skills/asheet/SKILL.md). Agents without skills support can use the CLI directly. Source installation requires Rust and a native build toolchain.

```sh
cargo install --git https://github.com/buer2777-boop/asheet.git --tag v0.6.1 --locked --bin asheet
```

**Upgrading from v0.6.0?** Drop the client name from the install command. All agents can use `asheet agent install` to write `.agents/skills/asheet/SKILL.md`. For a custom location, run `asheet agent install --skills-dir path/to/skills`. Repeating the command preserves existing files and reports `SKILL_CONFLICT` if the contents differ.

## Convert a table

The [Rust converter](scripts/convert.rs) supports all six directions between UTF-8 CSV, XLSX and ASheet. It runs locally without Excel or Python. Use a new output path for each conversion.

```sh
asheet convert orders.csv orders.asheet --key id
asheet convert orders.asheet review.xlsx --results
asheet convert source.xlsx sales.csv --sheet Sales --safe
```

An agent can send one object to `asheet convert --json` on stdin and close the stream.

```json
{"input":"orders.xlsx","sheet":"Orders","output":"orders.asheet","key":"id"}
```

Read the JSON receipt on stdout, including `losses`. A nonzero exit returns a JSON error on stderr. For `SHEET_REQUIRED`, choose from `sheets`. For `OUTPUT_EXISTS`, choose another path.

- ASheet imports need unique field names such as `product_id` without spaces. Columns default to strings. Omit `key` to generate a primary key or replace it with `"schema":"examples/sales-schema.json"` for [typed data](examples/sales-schema.json).
- Set `results` to true for calculated ASheet columns. Formulas, summaries and formatting do not transfer. XLSX output uses text to preserve identifiers. Blank cells and empty strings may merge. For CSV intended for spreadsheet apps, `safe` prefixes formula-like strings with an apostrophe.
- XLSX input reads stored values from one sheet. Select `sheet` for multi-sheet files. Formula and error cells stop conversion with their location. Use a values-only copy. Input is limited to 32 MiB, XLSX to 128 MiB declared uncompressed size and 2 million table cells. ASheet format limits also apply.

## ASheet v0.5.0 benchmark results

These results cover v0.5.0. The formal benchmark has yet to run on v0.6.1. [Benchmark archive](https://github.com/buer2777-boop/asheet/releases/download/v0.5.0/asheet-benchmarks-v0.5.0.zip) · [SHA-256](https://github.com/buer2777-boop/asheet/releases/download/v0.5.0/asheet-benchmarks-v0.5.0.zip.sha256)

On December 27, 2026, `gpt-6.1-terra` (medium reasoning) ran the same six office tasks with each of three toolsets. **All 18 trials passed without a correction. ASheet used the fewest model requests and tokens and had the shortest total elapsed time.**

|Toolset|First pass|Final pass|Model requests|Input tokens|Output tokens|Total tokens|Time (s)|
|---|---:|---:|---:|---:|---:|---:|---:|
|ASheet|6/6|6/6|17|130,501|2,496|132,997|211.66|
|CSV + Python|6/6|6/6|22|167,730|3,989|171,719|305.57|
|SQLite + SQL|6/6|6/6|22|163,606|2,960|166,566|307.85|

ASheet used 22.5% fewer tokens than CSV and 20.2% fewer than SQLite. Input counts include cached tokens. Elapsed time includes model latency and tool execution. A first pass can involve multiple requests, including clarification and verification.

### ASheet v0.4.0 vs. v0.5.0

The arrows compare the v0.4.0 baseline with the [field discovery build](https://github.com/buer2777-boop/asheet/commit/bcaf9c5) now designated v0.5.0. The second run took place before the version update, so both binaries reported 0.4.0. Their SHA-256 prefixes were `d7e641acd1dd` and `aca1ea5b1933`, respectively. Totals include all six trials per toolset, including failures.

|Toolset|First passes|Final passes|Model requests|Total tokens|Time (s)|
|---|---:|---:|---:|---:|---:|
|ASheet|6 → 6|6 → 6|16 → 17|190,453 → 132,997|255.90 → 211.66|
|CSV + Python|4 → 6|5 → 6|25 → 22|191,594 → 171,719|328.24 → 305.57|
|SQLite + SQL|4 → 6|5 → 6|19 → 22|164,515 → 166,566|211.97 → 307.85|

ASheet made one more model request but used **30.2% fewer tokens** and took **17.3% less time**. In trial 12, the model called `profile()` twice to inspect region, batch, and channel values without printing the whole table. Token use fell from 70,867 to 23,713, accounting for 82.1% of ASheet’s net token savings.

Both runs used the same model, task order, and budgets. The field discovery build added `distinct()` and `profile()`, and all three toolsets received updated instructions. Each task ran once per toolset. These results describe the full workflow and cannot isolate the effect of a single API, measure engine speed alone, or establish a repeatable win rate.

[Field discovery report](https://github.com/buer2777-boop/asheet/blob/v0.5.0/benchmarks/v1/next/balanced/reports/p0-18/RESULTS.md) · [Trial comparison (CSV)](https://github.com/buer2777-boop/asheet/blob/v0.5.0/benchmarks/v1/next/balanced/reports/p0-18/comparison.csv) · [Baseline report](https://github.com/buer2777-boop/asheet/blob/v0.5.0/benchmarks/v1/next/balanced/reports/18/RESULTS.md) · [Baseline trial 12 analysis](https://github.com/buer2777-boop/asheet/blob/v0.5.0/benchmarks/v1/next/balanced/reports/18/X2.md) · [Tasks](https://github.com/buer2777-boop/asheet/blob/v0.5.0/benchmarks/v1/next/plan-18.csv) · [Protocol](https://github.com/buer2777-boop/asheet/blob/v0.5.0/benchmarks/v1/next/balanced/README.md)

[Field discovery design](specs/p0-field-discovery.md) · [Offline validation](https://github.com/buer2777-boop/asheet/blob/v0.5.0/specs/p0-field-discovery-validation.md) · [Python examples](python/README.md)

## Example spreadsheet

In [sales-en.asheet](examples/sales-en.asheet), each row records a product, the number of units sold, and the unit price. The `@formula` section calculates revenue for each product. The `@summary` section adds the three amounts.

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
001,Product A,100,20.00
002,Product B,200,30.00
003,Product C,300,40.00
@formula
revenue = quantity * price
@summary
total_revenue = SUM(revenue)
```

For Product B, 200 units at CNY 30 each yield CNY 6,000. The ID stays `002` because the schema declares it as a string.

| ID | Product | Units sold | Unit price (CNY) | Revenue (CNY) |
| --- | --- | ---: | ---: | ---: |
| 001 | Product A | 100 | 20.00 | 2,000.00 |
| 002 | Product B | 200 | 30.00 | 6,000.00 |
| 003 | Product C | 300 | 40.00 | 12,000.00 |
| | **Total** | | | **20,000.00** |

## Quick start

### Windows x64 portable package

Download and extract [asheet-win-x64.zip](https://github.com/buer2777-boop/asheet/releases/download/v0.6.1/asheet-win-x64.zip) ([SHA-256](https://github.com/buer2777-boop/asheet/releases/download/v0.6.1/asheet-win-x64.zip.sha256)) and open PowerShell in the directory containing `asheet.exe`. The executable runs without a separate installation of Rust, Python, Node.js, or SQLite.

```powershell
.\asheet.exe validate .\sales-en.asheet
.\asheet.exe calculate .\sales-en.asheet
```

### Build from source

Run these commands from the repository root. The Windows x64 build requires stable Rust, MSVC x64, the Windows SDK, and PowerShell 7.

```powershell
cargo build --release --locked
.\target\release\asheet.exe validate .\examples\sales-en.asheet
.\target\release\asheet.exe calculate .\examples\sales-en.asheet
```

In either case, the calculation output should include `"summary":{"total_revenue":"20000.00"}`. ASheet encodes exact numbers as JSON strings to preserve precision.

### Optional check: preview an edit without saving

Run this script in the Windows portable package directory to check that an agent can inspect the effect of an edit before committing it.

```powershell
.\m2-smoke.ps1 -English
```

The script previews a change to Product B from 200 units to 180. At CNY 30 per unit, revenue for that row falls from 6,000.00 to 5,400.00 and total revenue falls from 20,000.00 to 19,400.00. The script then reads the original row again and checks the file hash. Look for `"sourceUnchanged": true` in the output.

[File format](specs/asheet-0.2.md) · [Agent request protocol](specs/m2.md) · [Commit and undo](specs/m3.md) · [Decimal arithmetic](specs/decimal-v1.md) · [Development guidelines](CONTRIBUTING.md) · [Python integration](python/README.md)

## License

This repository does not currently specify an open-source license for ASheet itself. The licenses in the portable package apply only to the corresponding third-party dependencies.
