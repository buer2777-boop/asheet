# 日常办公基准 · 统一说明版

[P0 正式报告与两轮对比](reports/p0-18/RESULTS.md) · [逐题变化](reports/p0-18/comparison.csv) · [上轮正式报告](reports/18/RESULTS.md)

P0 正式 18 项已完成。独立的[正式入口](p0_live/run.py)使用原批次模型、题序、预算及会话设置。运行前回放 P0 离线记录，正式目录拒绝覆盖。[对比程序](p0_live/compare.py)只读取两轮证据和复核标签，不调用模型。

## P0 字段探查版（离线）

[三组说明](p0.py)沿用原协议和题面，首轮工作区和 help.txt 同时追加通用的大表输出建议及本组接口提示。[固定脚本](offline_p0.py)使用独立构建，只有 P0 工作进程向 G6 开放 distinct 和 profile。X2 在受控进程里实际读取三列概况，另查一次单列枚举交叉验证，随后筛选并与独立裁判核对。其他题沿用原固定脚本。

使用原 Windows B2 环境和已校验的 B2-6-input。保留原 target/release/asheet.exe 用于校验历史数据来源。在仓库根目录执行以下命令。

```powershell
cargo build --offline --locked --release --target-dir target/p0-build
python -B benchmarks/v1/next/balanced/offline_p0.py 18
python -B benchmarks/v1/next/balanced/offline_p0.py 54
```

输出在独立的 target/offline-p0-18-* 和 target/offline-p0-54-* 目录中。每次记录引擎、源码、材料与数据清单摘要，全部通过后才写入 passed.json。没有正式执行选项。原版 runner.py 不加载新说明，历史配置绑定旧 Python 源码，重放历史证据需使用原始冻结环境和对应字节版本。详见[技术方案](../../../../specs/p0-field-discovery.md)。

## 原统一说明版

[18 项](../plan-18.csv) 与 [54 项](../plan-54.csv) 独立编号、独立运行。继续使用口语化任务，用户不指定代码、工具或算法。两版沿用各自既定题序。历史 18 项、ASheet 六题复测及 B2 原始成绩保持原判。

## 模型可见材料

[协议](protocol.py) 为三组提供相同的动作键、参数位置、运行限制、授权边界、收入定义和自然语言终答要求。工作区只补充本组的存储结构、读取接口、类型、写入、提交及冲突处理。相同区组共享业务口径和只读附件。Y4、Y7、Y9 申请确认所需的字段放在业务附件里。Y2 询问后才能获得地区信息。工具说明首轮直接可见，后续随可见历史传送，额外读取 help.txt 也计入成本。

三组说明按实际接口编写，没有填充到相同长度。用本地 o200k_base 估算的首轮可见 JSON 平均长度如下，未包含提供方系统开销和未打开的附件。

|题单|CSV + Python|SQLite + SQL|ASheet|
|---|---:|---:|---:|
|18 项|478|479|611|
|54 项|488|489|621|

Y5、Y8、Y9 的交付明细允许 UTF-8 文件开头的一个 BOM。仅在解析副本时移除这三个字节，继续校验表头、列序、行序、数值和全部单元格。授权绑定原始字节。Y9 确认后即使只增删 BOM 也会使原授权失效。输入表、订单草稿及旧裁判保持不变。

## 离线验证

在仓库根目录的 Windows PowerShell 执行。运行依赖本机 B2 受控环境、B2-6-input、冻结版本以及旧批次的校验材料。默认不创建提供方客户端。只用固定程序运行受控工具，检查正式状态、输出、授权、重开结果和事件记录。

```powershell
python -B benchmarks/v1/next/balanced/test_balanced.py -v
python -B benchmarks/v1/next/balanced/runner.py 18
python -B benchmarks/v1/next/balanced/runner.py 54
python -B benchmarks/v1/next/balanced/verify_offline.py
```

已有两套预检记录时可单独运行最后一行，只读取当前配置的封存证据。预检在独立临时工作区并行模拟，正式入口始终按清单串行提交。固定程序只给 anomalies.csv、results.csv、decisions.csv 加 BOM。用于发布的 orders.csv 草稿保持原编码。

每个配置在 target 下创建带摘要的独立离线目录，已有目录拒绝覆盖。新一轮正式试次需要另行授权。正式入口必须显式指定 --live，先重放匹配版本的全部离线记录。正式输出目录为 target/balanced-18 或 target/balanced-54。使用 gpt-6.1-terra、medium，逐题独立启动，不复用旧回复。单题 300 秒、20 次工具、输入 250,000、输出 8,000 Token。两个入口当前都继承短版批次软上限 72 次请求、60 万输入、1.8 万输出，逐轮返回后检查。54 项正式执行前需要另定批次预算。达到阈值、提供方缺测或环境异常时保留现有证据并停止，禁止用缺失值补零。

## 计分和报告

[汇总程序](report.py) 对照冻结配置、试次封存、原始请求 ID 和计量回放。自然语言终答、首个错误、纠错过程、澄清和复核证据由人工按任务验收条件检查。复核文件使用 UTF-8 JSON，键为试次 ID，值为两项数组，第一项为标签，第二项为判定依据。未通过机器检查的试次不得标成功。

|标签|含义|
|---|---|
|first|首次有效执行完成且无纠错。正常探查、分页、预定澄清和复查允许多轮。|
|recovered|错误执行后在同一试次预算内纠正，最终通过。|
|fail|业务、交付或授权要求未满足。|
|limit|单题超限，计入有效分母。|
|environment|环境或协议故障，单列。|
|interrupted|批次预算中断，单列。|

以 18 项为例，正式批次结束且复核完成后执行以下离线命令，输出目录须为新目录。

```powershell
python -B benchmarks/v1/next/balanced/report.py 18 review.json target/balanced-18-report
```

- trials.csv 逐题列出标签、请求、工具、脚本、输入、缓存、输出、推理、合计、代码量、耗时与封存摘要。模型请求包含终答和纠错。缓存与推理分别包含在输入和输出中。代码量为本地估计，不重复计入总量。
- summary.json 的 all_trials 汇总所有已运行试次，包含失败成本。首次与最终成功率同时报告全量和有效分母，后者排除环境故障及批次中断。未启动数量单列。
- common_pass 和 common_first 按区组分别取 ASheet 与两种对照的交集，以及三方交集。只纳入计量完整且满足指定成功条件的同题记录，避免将不同规模的同名任务配对。每项列出配对数、逐对比值中位数和合计比值。时间加速比为对照秒数除以 ASheet 秒数。其余节省率为 1 减 ASheet 用量除以对照用量。缺测或分母为零时记 null。
