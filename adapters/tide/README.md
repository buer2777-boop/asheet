# @asheet/tide 0.4

Node 24 / Electron 主进程使用，运行时无需 npm 依赖。工作簿 ID 来自用户授权，程序路径和数据目录由宿主决定。不得把任意 request 暴露给渲染进程。

```ts
import { ASheet } from '@asheet/tide'
const sdk = ASheet.bundled(resourceDir, dataDir)
const stop = sdk.subscribe('sales-demo', showIncome, showError)
// 组件卸载时调用 stop()
const published = await sdk.income('sales-demo', 1)
const current = await sdk.request({op:'head',book:published.book})
if (current.revision > published.revision) showNotice('源数据已更新')
```

先导入销售表，再订阅已有工作簿。金额、数量与文本按字符串传递。返回的 revision 是受控工作簿整数版本。每次请求前协商 0.4.x、0.5.x 或 0.6.x 版本及能力。默认每个子进程 30 秒、输入 1 MiB、输出合计 2 MiB。提交前持久保存 requestId、previewId 与 baseRevision，遇到 COMMIT_UNCERTAIN 通过 receipt 核实三者，勿自动重新提交。目录监听适用于本地磁盘，休眠或断开后应重新订阅。

从仓库根目录构建 cargo build --release --locked 并运行 scripts/package.ps1。在 adapters/tide 运行 npm ci、npm test 和 npm pack。Windows 集成项目在添加主进程和小组件代码后，可用 scripts/stage-tide.ps1 -TideRoot 路径 更新随附资源。
