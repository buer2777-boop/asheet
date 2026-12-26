# ASheet Benchmark v1 · 第一轮公开集

**当前实施以 [方案 B2](TRIALS-54-B2.md) 和 [B2 Python 接口](B2-PYTHON-API.md) 为准。** 已提供 [B2-2 本地封装](../../python/README.md)、[B2-3 受控宿主](b2/README.md)、[B2-4 三组数据与独立裁判](b2/B2-4.md)、[B2-5 五条路径性能复测](b2/perf/README.md)、[B2-6 全流程模拟与回放](b2/B2-6.md) 和 [B2-7 独立联调](b2/B2-7.md)。[B2-8 正式测试已按用户要求停止](b2/B2-8-STOPPED.md)，21 题封存，1 题中断，32 题未启动。

历史资料见 [54 个试次实施规范 · 方案 B](TRIALS-54.md)、[方案 B 数据与离线校验](b54/README.md)和[汇总与常驻 CLI 优化复测](OPTIMIZATION.md)。方案 B 已完成离线准备，27 个跨规模模型试次和 27 个业务模型试次均未启动。[旧版十行方案](TRIALS-54-legacy.md)与旧核验记录仅作历史参考。下文保留优化前数据。

2026-12-26，Windows 11，ASheet 0.4.0 release，基线 12b020a。见[评测协议](PLAN.md)、[结果表](RESULTS.md)、[原始数据](results/)、[环境](results/environment.json)及[模型试次取舍](DESIGN.md)。本轮是公开预实验，未发布正式模型排名。

## 发现

1. **汇总是单行预览的主要耗时来源。** 10 万行中间一条销量从 200 改到 180，0、1、20 个同列 SUM 的中位耗时分别为 7.40、4,204.85、86,117.20 微秒。一个 SUM 下改无关文本只用 4.80 微秒，一次改 100 行为 5,101.70 微秒。应优先评估重复汇总共享和批量预览，任何优化都要保留十进制按序求和语义。20 个相同 SUM 是压力测试，不能代表所有业务公式。
2. **重复查询应优先验证会话复用。** 同一 10 万行数据、相同 1,000 个随机主键，CLI 逐次启动共 130,244 ms，Session 含初始化共 131.78 ms，其中初始化 128.34 ms。SQLite 已有索引共 43.45 ms，CSV 读入字典共 86.79 ms。Session 尚未计 IPC、鉴权或持久化，不能据此预言服务端最终加速比。
3. **全文体积没有显示相对 CSV 的明显优势。** 10 万行 ASheet 和 CSV 加规则只差 20 B 和 5 个 o200k_base Token。这个结果取决于共享的 CSV 数据区及规则编码。紧凑 JSON 约 354 万字节，压缩后差距变小。
4. **可靠性与成本需要一起看。** 每天对 1 万行中的一条记录做读取、预览、提交、重开核对。30 次提交后完整重开一致，数据库从首日 598,016 B 增至 8,585,216 B。实现按修订保存快照，文件还包含其他表与索引。仅统计 SQLite 主文件。[模拟日期记录](results/month.json)
5. **当前有明确的规模上限。** 17,000,220 B 的百万行四字段输入在第 500,001 条记录返回 LIMIT_EXCEEDED，原因是单元格数量。没有百万行耗时成绩。[原始诊断](results/limits.json)

## 实施范围

|阶段|已完成|待完成|
|---|---|---|
|P0–P1|冻结公开集口径，8 类 × 3 规模共 24 组，逐行和汇总核对、另存、重开、篡改负控，原有 release 测试 34 项通过|隐藏与泛化集，完整变量组合|
|P2 A|7 种表示 × 3 规模，字节、压缩、文本 Token、输入值读回|等价解析计时、结构读取、物理写入量、Git 差异、损坏与交付依赖|
|P2 B|40 组常驻请求、6,000 个计时样本，初始解析和 Session 构造另存|系统冷启动、多引擎全量及数值性能矩阵|
|P2 D|重复主键、循环、只读列、混合非法批次、取消、重复提交、旧预览、撤销、特殊文本及回执落库失败回滚|真实断电、容量耗尽、只读文件系统、模型指令注入等|
|P3|指定模型的 3 对只读试次，逐轮决策及用量|原生工具可用性、写入、歧义、冲突及成本账单|
|P4–P5|方案 B 三档数据、独立裁判、54 份程序对照、三组隔离探针和[客户端与审计的 27 个模拟场景](b54/AUDIT.md)已校验|真实服务联调与 54 个正式试次均未启动|
|P6|30 个模拟日，7 条路径的 1/10/100/1000 次查询累计时间|跨模型交接、混合业务及人工开发成本|
|P7|公开集原始记录和可重建明细|正式报告依赖后续评测|

## 实验口径

- [数据生成与裁判](correctness.py)使用整数分和 Decimal，DS02 为 85 折逐行舍入、DS03 正负交替、DS04 距阈值的绝对偏差、DS05 库存补足、DS06 特殊文本与重名、DS07 为 100 输入列、DS08 为 20 层链。DS01 为销售。非目标字段负控刻意不改变汇总。DS06 不涵盖所有缺失值语义。[记录](results/fixtures.json)
- [故障记录](results/safety.json)和[额外注入](results/fault.json)使用临时 ASHEET_HOME。向回执表插入前用 SQLite 触发器中止事务，重开检查版本与回执，移除故障后同一请求再发两次。模拟存储错误不能代替真实崩溃。
- [引擎测量](engine.rs)使用固定 X、200、30.00，计时只含 Session::request。first/middle/last 为三个位置，batch 为前 100 条，unrelated 为只改产品名，find 为全部匹配只取一条，read 和 explain 针对收入。每进程打乱规模与汇总组合，组内轮换操作。每个组合的 parse_us 和 init_us 在各操作行重复附带，统计时按进程、规模和汇总数去重。峰值按 Windows PeakWorkingSet 轮询。未隔离机器后台负载，部分测试与其他进程时间重叠。
- [格式与复用](formats.py)使用 7 位主键，销量 1 至 200、单价 1 至 99,999 分，随机种子 261226。CSV 附同一 schema 和规则，JSON 附规则，cells 额外保存冗余逐行公式。XLSX 价格为精确文本、单独规则页，SQLite 保存整数分、视图及规则。核对还原后的输入，不宣称原生公式兼容。zlib 对各交付文件独立压缩。
- 复用计时从现有文件开始，模块已载入。CSV 和 XLSX 建字典，Pandas 预计算并建索引，DuckDB 从 CSV 建表及索引，SQLite 直接打开现有索引库。CLI 每次包含进程、解析、复算和 JSON 解码，初始化栏仅为计时开销。[Session](reuse.rs)在单独进程中从读文件开始计时，不含进程启动。每次核验同一主键的收入。单轨迹为探索性数据，缓存与首次开销不完全对称。模拟 30 天为独立脚本回放。
- [模型预实验](protocol.py)固定 Codex CLI 0.170.0、gpt-6.1-terra、high、每题 90 秒、最多 4 回合、1,000 行。每轮新会话显式回传历史，模型选择 read、preview 或终答，宿主限定两种只读操作。G6 通过 ASheet 文件 CLI，G8 是 CSV 加局部接口。同一数据的查收入、改销量的影响、两单合计各一对。6 次全部答对，14 个回合，8 次查询均选择 read，没有使用 preview。两侧可见能力相同，无法据此推断原生接口优势。输入包含 CLI 固定上下文，缓存与推理数为子项，无账单。此前模型名不可用及旧模型沙箱拦截记录在 [excluded](results/excluded/)，不参与计分。原生只读入口 pilot.py 已改为指定模型，未用新模型重跑。
- 模型规模说明见 [DESIGN.md](DESIGN.md)。没有把 4,050 当成执行预算。

## 复现

仓库根目录使用 PowerShell 7、Rust MSVC、Python 3.13。若机器已安装 Rust，可跳过本机私有环境脚本。推荐新建虚拟环境。输出使用空目录，避免覆盖历史。

```powershell
if (Test-Path .tools/local.ps1) { . .\.tools\local.ps1 }
python -m pip install psutil==7.2.2 tiktoken==0.13.0 pandas==3.0.2 openpyxl==3.1.5 duckdb==2.0.1
cargo build --locked --release
cargo build --locked --release --example benchmark_v1 --example reuse_v1
$out = "target/v1-$(Get-Date -Format yyyyMMdd-HHmmss)"
New-Item -ItemType Directory $out
cargo test --locked --release > "$out/regression.txt"
foreach ($stage in 'correctness','measure','formats','extra') {
    python -X utf8 -B "benchmarks/v1/$stage.py" $out
    if ($LASTEXITCODE -ne 0) { throw $stage }
}
python -X utf8 -B benchmarks/v1/report.py $out > "$out/RESULTS.md"
```

首次使用 tiktoken 需缓存 o200k_base。实测 DuckDB 安装在 target/v1-libs，脚本优先从该目录加载。模型调用独立于上述命令，执行 `python -X utf8 -B benchmarks/v1/protocol.py $out 1` 会使用当前登录账号执行 6 个试次。只复查存档可运行 `python -X utf8 -B benchmarks/v1/report.py benchmarks/v1/results`，无需模型或重跑引擎。
