# 改枪模块验收

使用当前发布的物品目录和各模式经济数据。带写入的实库用例均使用数据库副本，WebUI 用例使用独立测试库。

## 修复及证据

| 范围 | 核验 |
|---|---|
| 从零优化 | 已知非武器物品不能作为枪身。人机与后坐边界、必装类别、禁用件、冲突和采购容量进入结构搜索。共享槽位合并所有父链的兼容事实，截断分支缺少必需槽时拒绝整枝。武器结构和采购都改用显式栈，1,010 个必装槽的用例覆盖原递归深度问题。 |
| 大型候选图 | 先寻找可行结构，增量模式优先验证原配。找到可行结构后预留整树复验时间。当前实库 M4A1 必装消音器、排除 Radian Model 1 配件并约束人机为 50–60 的用例，25 秒时限内返回 `FEASIBLE`。数据或候选截断时不报告全局分数上界。 [CLI 回执](../../.test-runs/loadout-audit-20261212/live-m4a1-strict-final.json) |
| 官方预设 | M4A1 默认预设在净预算 0 时返回保留原配的可行结果，净支出 0 ₽。求解超时、取消、无法判定和确实无解使用不同错误状态。预设入口支持必选、排除和属性门槛。 [CLI 回执](../../.test-runs/loadout-audit-20261212/live-m4a1-preset-retest.json) |
| 替代、重价、冻结与导出 | PVE PM 以人机 92 保存，拒绝低于 90 的替代件。应用合格替代件后为人机 90，含枪身重价 56,551 ₽。已验证派生结果的父 ID、跨模式拒绝、原结果不变和 Markdown 导出。手工树验证也会拒绝向空允许列表的槽位安装配件。 [实库日志](../../.test-runs/loadout-audit-20261212/live-lifecycle.txt) |
| 预算和权重敏感性 | 最低价基准使用独立的成本目标，保持真实属性。手写两配件样本在人机门槛 51 与 55 时分别选择 10,000 ₽ 和 20,000 ₽ 的可行基准。两种敏感性扫描均在实库完成。 [实库回执](../../.test-runs/loadout-audit-20261212/live-sensitivity.json) |
| 头部兼容 | 验证 Kiver-M 头盔和指定护面组成的完整安装链。 [实库回执](../../.test-runs/loadout-audit-20261212/live-head.json) |
| WebUI | 修复首页在 bootstrap 返回前发送受保护请求的竞态与 favicon 缺失。2560×1440 无头 Chrome 走通六个入口和错误状态，浏览器脚本错误、控制台错误和外部请求均为零。 [浏览器回执](../../.test-runs/loadout-audit-20261212/browser-evidence.json) |

## 静态检查与发布

- 改枪相关 766 项测试单独通过；CLI 全量分组与补跑合计 1,630 项通过，0 项跳过。含分支的总覆盖率为 95.09%，单独分支覆盖率为 91.32%。全量中一个测试替身缺少新增的武器类型事实，补齐后适配器模块 39 项通过。 [改枪回归](../../.test-runs/loadout-audit-20261212/final-module-tests.txt) · [通过计数](../../.test-runs/loadout-audit-20261212/cli-audit-result.json) · [覆盖率](../../.test-runs/loadout-audit-20261212/cli-audit-coverage.txt)
- CLI 的 `ruff check src tests`、`ruff format --check src tests` 通过。生产源码和改枪相关测试的 strict mypy 检查通过。全项目 `mypy src tests` 在未改动的仪式测试报一条 `resolve_acquisition` 导出声明错误。
- WebUI 后端 9 项测试通过，覆盖命令参数映射、任务取消、来源校验和冻结目录。CLI 与 WebUI wheel 均已构建并在独立环境离线安装，`tarkov --format json about` 和 `tarkov-webui --help` 均返回成功。
- 九份 M3 独立金样本的结构、约束和哈希验证通过。项目无 Git 仓库，改动通过任务开始前的源码副本对照复核。 [源码差异](../../.test-runs/loadout-audit-20261212/core-changes.diff)

## 验收限制

大图仍可能在给定时限内无法证明全局最优。`FEASIBLE` 表示方案已复验，只有完整的候选与采购证据和求解证明才能支持 `OPTIMAL`。
