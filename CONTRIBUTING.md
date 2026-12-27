# ASheet development guidelines · 开发规范

ASheet is an independent spreadsheet engine for any agent. Keep computation local, minimize the data sent to the model and protect correctness. Any agent with process access must be able to use the CLI and JSON protocol without a particular model, client, plugin or desktop application.

ASheet 是面向所有 Agent 的独立电子表格引擎。在保证结果正确、数据可靠的前提下，通过本地计算和按需取数降低 Token 消耗与任务耗时。只要能调用进程，Agent 就可以通过 CLI 和 JSON 完成工作。

## Scope · 产品边界

- Keep the engine, file formats, protocols, generic bindings and portable skills independent of client identity. Application owners maintain their own adapters, workflows, tests and deployment scripts outside this repository.
- 核心引擎、文件格式、协议、通用语言绑定和技能说明均应独立于具体客户端。应用专属适配、业务流程、测试和部署脚本由应用方在外部维护。
- Negotiate capabilities with `version --json`. Select destinations through user-supplied paths. Document protocol changes, migration steps and the first supporting capability.
- 通过 `version --json` 探测能力。路径由调用方配置。协议变更须说明能力标识和迁移方式。

## Design review · 设计评审

1. Describe a task using only the public interface. Verify it with a standalone CLI test using temporary files or a temporary `ASHEET_HOME`.
   用公共接口描述任务，并在临时文件或独立数据目录中完成 CLI 验证。
2. Prefer local aggregation, filters, projections and bounded discovery. Report incomplete results explicitly. Never silently drop values, precision, revision checks or commit receipts to save tokens.
   优先使用本地聚合、筛选、选列和有界探查。明确标记不完整结果，保留数值精度、版本校验和提交回执。
3. For efficiency claims, compare correctness, input and output tokens, model requests, tool calls and elapsed time under equivalent conditions. Identify versions, budgets and limitations. Separate offline checks from formal model runs.
   评估效率时，在同等条件下比较正确率、输入输出 Token、模型请求、工具调用和耗时。注明版本、预算和局限，区分离线验证与正式模型测试。

## Before merging · 合并前验证

- Run `cargo fmt --check` and `cargo test --release --locked`. Cover success, errors, limits and retry behavior for changed interfaces.
- Run the [Python integration tests](python/README.md) against the newly built CLI when touching shared behavior.
- Check both READMEs and the relevant protocol documents. For packaging changes, build from a clean checkout, inspect the ZIP and run the bundled smoke tests in a fresh directory.
- 检查中英文自述、接口文档及相关回归测试。修改打包流程时，从干净源码构建，在独立目录解压并运行随包验证脚本，确认包内只有通用组件。
