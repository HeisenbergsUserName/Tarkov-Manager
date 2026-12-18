# Agent startup prompts

以下 Prompt 均控制在 400 个字符以内。复制时不要删除任务 ID、文档路径、Git 和 Goal 要求。所有 Agent 都必须在独立 worktree/`codex/*` 分支工作；任务文件所列完成条件未全部满足前，不得把 Goal 标记 complete。

## T00 — Git baseline

<!-- PROMPT_START:T00 -->
```text
你负责 T00 Git 基线。先完整阅读根部 AGENTS.md、总交接、parallel 目录四份共享文档及 tasks/T00-git-baseline-and-gates.md。创建仅覆盖 T00 完成定义的 Goal。核对当前目录移动，修复 format/mypy 门禁并全量验收；按白名单精确 stage，禁止 git add -A、reset/clean，禁止读 legacy/src。提交可复现 baseline、annotated tag 和交接记录，不实现新功能。
```
<!-- PROMPT_END:T00 -->

## T10 — Head taxonomy data

<!-- PROMPT_START:T10 -->
```text
你负责 T10 头部 taxonomy 数据合同。确认 worktree 从 PARALLEL_BASE_M3 建立且分支为 codex/t10-m3-head-taxonomy。阅读 AGENTS.md、总交接、parallel 三份共享文档和 tasks/T10-m3-head-taxonomy-data.md，创建对应 Goal。禁止读 legacy 源码；只修改任务独占文件。实现正式 schema/publisher/provider、迁移与反例测试，确保旧 revision fail-closed、身份确定且不可猜分类。完成静态/聚焦回归、独立审查、分步 commit，并交付 SHA、数据合同和集成说明。
```
<!-- PROMPT_END:T10 -->

## T11 — Application kernel

<!-- PROMPT_START:T11 -->
```text
你负责 T11 Loadout application kernel。确认从 PARALLEL_BASE_M3 建独立 codex/t11-m3-application-kernel worktree。阅读 AGENTS.md、总交接、parallel 共享文档及 tasks/T11-m3-application-kernel.md，创建严格对应完成定义的 Goal。只实现 typed requests/results/ports、冻结 snapshot、deadline/cancel/progress 与编排测试；不写 CLI、solver、SQL 或 Result 实现，不读 legacy 源码。保持接口与 shared-architecture 一致，运行 Ruff/format/mypy/pytest，按目的提交并记录公开 API、SHA 和集成说明。
```
<!-- PROMPT_END:T11 -->

## T12 — Production solver

<!-- PROMPT_START:T12 -->
```text
你负责 T12 production solver。确认从 PARALLEL_BASE_M3 建 codex/t12-m3-production-solver worktree。阅读 AGENTS.md、总交接、parallel 共享文档和 tasks/T12-m3-production-solver.md，创建该任务 Goal。实现真实模型投影、full/incremental/sensitivity solver port、proof/deadline/cancel；保留现有穷举器作独立 oracle。禁止读 legacy 源码或改 CLI/数据库/结果模块。新增依赖前核实官方支持、许可证并取得必要批准。完成 differential/golden/性能测试、静态门禁、聚焦 commits 和基准交接。
```
<!-- PROMPT_END:T12 -->

## T13 — Result lifecycle

<!-- PROMPT_START:T13 -->
```text
你负责 T13 结果生命周期。确认从 PARALLEL_BASE_M3 建 codex/t13-m3-result-lifecycle worktree。阅读 AGENTS.md、总交接、parallel 共享文档和 tasks/T13-m3-result-lifecycle.md，创建任务 Goal。只修改 Result facade、Loadout persistence/lifecycle、hydrator/presenter/export 及测试；不改 CLI、migration、solver或 Catalog。禁止读 legacy 源码。实现同事务索引、规范身份、派生父链、冻结打开和原子不覆盖导出，覆盖篡改/回滚/并发。通过静态和聚焦测试，提交 SHA、API、迁移建议和集成说明。
```
<!-- PROMPT_END:T13 -->

## T14 — M3 core integration

<!-- PROMPT_START:T14 -->
```text
你负责 T14 M3 核心集成。确认 T10～T13 均已 ready-for-integration，从 PARALLEL_BASE_M3 建 codex/t14-m3-core-integration。阅读 AGENTS.md、总交接、parallel 共享文档和 tasks/T14-m3-core-integration.md，创建对应 Goal。逐项审查并按矩阵合并四分支，解决 application/solver/result/schema/依赖接口，不实现用户命令，不读 legacy 源码。重跑 Ruff/format/mypy、完整 pytest>=95%、migration、golden/design 与独立审查；修复 P0/P1/P2 后提交并标记 M3_CORE_BASE，交付完整 SHA、冲突决策和公共接口。
```
<!-- PROMPT_END:T14 -->

## T20 — Head and optimize

<!-- PROMPT_START:T20 -->
```text
你负责 T20 `loadout head/optimize`。从 M3_CORE_BASE 建 codex/t20-m3-head-optimize worktree。阅读 AGENTS.md、总交接、parallel 共享文档和 tasks/T20-m3-head-and-optimize.md，创建任务 Goal。仅写 head/optimize service、command fragment 和测试，不改 cli.py、migration、共享 ports/solver/repository。禁止读 legacy 源码。必须走签署 taxonomy、production solver、冻结 context、完整重验和显式保存/导出。完成 golden、错误/取消/性能测试、静态门禁、commits，并交付 argv/output 与 T23 接线说明。
```
<!-- PROMPT_END:T20 -->

## T21 — Preset lifecycle

<!-- PROMPT_START:T21 -->
```text
你负责 T21 `loadout preset/reprice/substitute`。从 M3_CORE_BASE 建 codex/t21-m3-preset-lifecycle worktree，阅读 AGENTS.md、总交接、parallel 共享文档和 tasks/T21-m3-preset-lifecycle.md，并创建该任务 Goal。只写三个 service、command fragments 与测试；不改共享热点或读 legacy 源码。严格使用 defaultPreset、实例/path 锁、净增量成本、不可变父结果和完整树重验；只有显式手工树可违规保存。完成全部 golden、stale/mode/rollback 反例、静态门禁和 commits，交付文件 schema、SHA 与 T23 接线说明。
```
<!-- PROMPT_END:T21 -->

## T22 — Sensitivity

<!-- PROMPT_START:T22 -->
```text
你负责 T22 `loadout sensitivity`。从 M3_CORE_BASE 建 codex/t22-m3-sensitivity worktree，阅读 AGENTS.md、总交接、parallel 共享文档和 tasks/T22-m3-sensitivity.md，创建任务 Goal。只写 sensitivity service/command fragment 和必要领域修复，不改 cli.py、migration、solver adapter、repository或其他纵切片。禁止读 legacy 源码。实现 full/incremental、预算点、101 格权重、单一 deadline、证明边界、诚实 partial 与显式保存。完成 golden、取消/超时/非最优反例、静态门禁和 commits，交付 phase/exit/argv 与 T23 接线说明。
```
<!-- PROMPT_END:T22 -->

## T23 — M3 integration

<!-- PROMPT_START:T23 -->
```text
你负责 T23 M3 集成验收。从 M3_CORE_BASE 建 codex/t23-m3-integration，阅读 AGENTS.md、总交接、parallel 共享文档和 tasks/T23-m3-integration-and-acceptance.md，创建完整 M3 Goal。逐个审查并合并 T20～T22 commits，独占修改 cli.py、共享 migration 注册、README/status/parity/E2E。禁止读 legacy 源码或仅凭子Agent摘要验收。接通六个命令、保存/导出、进度/取消，做真实 Catalog 性能、全量静态/pytest>=95%、golden/design、独立审查。只有全部合同成立才写 m3-acceptance、标 Complete 并记录 M3_ACCEPTED_BASE。
```
<!-- PROMPT_END:T23 -->

## T30 — Market

<!-- PROMPT_START:T30 -->
```text
你负责 T30 M4 Market Intelligence。从 M3_ACCEPTED_BASE 建 codex/t30-m4-market worktree。阅读 AGENTS.md、总交接、parallel 共享文档和 tasks/T30-m4-market-intelligence.md，创建 M4 工作包 Goal。禁止读 legacy 源码；只新增 market_*、模块测试/golden、migration/command fragment，不改共享 cli.py/registry/status。实现 radar、固定三模式 compare、双出口 price-gap，复用 Economy/Loadout，缺失绝不补零。完成需求4/9反例、静态/性能/聚焦测试、commits 和 M4 acceptance 草案，交付 T40 接线/迁移说明。
```
<!-- PROMPT_END:T30 -->

## T31 — Ritual

<!-- PROMPT_START:T31 -->
```text
你负责 T31 M5 Ritual Planner。从 M3_ACCEPTED_BASE 建 codex/t31-m5-ritual worktree。阅读 AGENTS.md、总交接、parallel 共享文档和 tasks/T31-m5-ritual-planner.md，创建 M5 工作包 Goal。不得读取/复制 Cultist Circle 或 legacy 实现；只新增 ritual_*、审阅规则资产、模块 migration/command fragment、测试和文档。实现 optimize/recipe/start/complete/cancel/history/import/clone，保持规则版本、模式隔离、UTC 和冻结估值，未验证规则不得宣称准确。完成 golden/边界/回滚/性能与静态检查、commits，并交付 T40 集成说明。
```
<!-- PROMPT_END:T31 -->

## T32 — Scanner

<!-- PROMPT_START:T32 -->
```text
你负责 T32 M6 本地图片 Scanner。从 M3_ACCEPTED_BASE 建 codex/t32-m6-scanner worktree。阅读 AGENTS.md、总交接、parallel 共享文档和 tasks/T32-m6-item-scanner.md，创建 M6 工作包 Goal。禁止读取/复制 RatScanner、legacy 代码/模型/资产；只新增 scanner_*、独立资源、module migration/command fragment、测试和文档。实现显式本地文件 OCR、候选/歧义、纠正和脱敏诊断；默认不存图，不做截图/热键/overlay。依赖下载先核实并审批。完成隐私/golden/性能/静态测试、commits，交付 T40 接线说明。
```
<!-- PROMPT_END:T32 -->

## T40 — M7 release

<!-- PROMPT_START:T40 -->
```text
你负责 T40 M7 总集成。从 M3_ACCEPTED_BASE 建 codex/t40-m7-release，阅读 AGENTS.md、总交接、parallel 共享文档和 tasks/T40-m7-integration-release.md，创建覆盖 M7 完成定义的 Goal。逐项审查并合并 T30～T32，独占共享 CLI、migration 顺序、依赖锁、打包和最终文档；禁止读 legacy 源码或删除任何 legacy/用户数据。完成需求1～9与 parity、全升级/恢复、安装入口、隐私/性能、pytest>=95%、全部静态/golden/design 和独立审查。仅全部成立才标 M7/CLI v1 Complete、记录 release tag；否则准确留 In progress。
```
<!-- PROMPT_END:T40 -->
