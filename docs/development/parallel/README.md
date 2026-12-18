# Parallel development work packages

状态：规划基线 1（2026-09-28）
适用项目：`.`
目标：让多个 Agent 基于同一个 Git 基线，在独立 branch/worktree 中并行完成 M3～M7，同时维持 clean-room、模块所有权和可审计验收。

## 必读顺序

每个接手 Agent 只需按以下顺序读取，不需要浏览 legacy 源码：

1. 仓库根部 `AGENTS.md`；
2. [`../agent-handoff-2026-09-28.md`](../agent-handoff-2026-09-28.md)；
3. [`shared-architecture.md`](shared-architecture.md)；
4. [`git-worktree-workflow.md`](git-worktree-workflow.md)；
5. [`ownership-and-merge-matrix.md`](ownership-and-merge-matrix.md)；
6. 自己的 `tasks/Txx-*.md`；
7. 任务文件中明确列出的需求、决定和 golden。

不要读取 `projects/legacy/src` 或 `projects/legacy/tests`。旧项目只能按正式合同允许的方式作为黑盒执行证据或显式迁移输入。

## 为什么不能马上建立多个 worktree

当前 Git `HEAD` 是 `04b3a494373f`，分支是 `main`，但 `docs/`、`projects/cli/`、`projects/legacy/` 和 `AGENTS.md` 尚未被 Git 跟踪；根目录同时保留大量移动前文件的删除状态。若现在直接从 `HEAD` 建 worktree，其他 Agent 得不到当前 clean-room 项目。

因此 **T00 是所有并行任务的硬前置**：先审核目录移动和当前测试基线，再建立一个包含当前项目状态的正式 Git commit/tag。T00 完成前不得启动 T10～T40。

## 任务波次

```text
Wave 0（串行）
  T00 Git baseline and gate restoration
       ↓ 产生 PARALLEL_BASE_M3

Wave 1（四项并行）
  T10 Head taxonomy data       T11 Loadout application kernel
  T12 Production solver        T13 Result lifecycle/presentation
       └──────────────┬──────────────┘
                      ↓
  T14 M3 core integration checkpoint（串行）
                      ↓ 产生 M3_CORE_BASE

Wave 2（三项并行）
  T20 Head + optimize vertical slice
  T21 Preset + reprice + substitute vertical slice
  T22 Sensitivity vertical slice
       └──────────────┬──────────────┘
                      ↓
  T23 M3 integration, CLI, performance and acceptance（串行）
                      ↓ 产生 M3_ACCEPTED_BASE

Wave 3（三项并行）
  T30 Market Intelligence (M4)
  T31 Cultist Ritual Planner (M5)
  T32 Item Scanner CLI (M6)
       └──────────────┬──────────────┘
                      ↓
Wave 4（串行）
  T40 M7 integration, packaging and retirement assessment
```

## 工作包一览

| ID | 任务 | 可并行波次 | 主要独占写入范围 | 完成产物 |
|---|---|---|---|---|
| [T00](tasks/T00-git-baseline-and-gates.md) | Git 基线、当前静态门禁和并行接口冻结 | Wave 0 | 当前全树；完成后释放 | 可复现 baseline commit/tag、全绿静态门禁、更新后的进度证据 |
| [T10](tasks/T10-m3-head-taxonomy-data.md) | 头部 taxonomy 正式数据合同 | Wave 1 | Catalog taxonomy migration/publisher/provider | 签署 taxonomy、fail-closed repository、审查证据 |
| [T11](tasks/T11-m3-application-kernel.md) | Loadout application kernel | Wave 1 | application DTO/ports/snapshot orchestration | 统一请求/结果、execution pipeline、测试 doubles |
| [T12](tasks/T12-m3-production-solver.md) | Production solver 与真实模型投影 | Wave 1 | solver port/model/adapter | full/incremental/sensitivity solver、proof/deadline/cancel |
| [T13](tasks/T13-m3-result-lifecycle.md) | Result 生命周期与投影 | Wave 1 | Result facade、Loadout persistence/presenter/export | save/open/derived/export/hydration 一致合同 |
| [T14](tasks/T14-m3-core-integration.md) | M3 核心集成 checkpoint | Wave 1 收口 | Wave 1 共享接口、依赖与集成测试 | 已审查的 `M3_CORE_BASE` commit/tag |
| [T20](tasks/T20-m3-head-and-optimize.md) | `loadout head` + `loadout optimize` | Wave 2 | head/optimize service 与命令 fragment | 两个可集成纵切片及验收测试 |
| [T21](tasks/T21-m3-preset-lifecycle.md) | `preset/reprice/substitute` | Wave 2 | preset/lifecycle services 与命令 fragment | 增量、重价、替代、显式违规保存纵切片 |
| [T22](tasks/T22-m3-sensitivity.md) | `loadout sensitivity` | Wave 2 | sensitivity service 与命令 fragment | full/incremental axes、partial、selected save |
| [T23](tasks/T23-m3-integration-and-acceptance.md) | M3 集成与验收 | Wave 2 收口 | `cli.py`、migration 注册、M3 文档与 E2E | 六个命令、性能、parity、`m3-acceptance.md` |
| [T30](tasks/T30-m4-market-intelligence.md) | Market Intelligence | Wave 3 | `market_*`、market tables/tests/docs | radar/compare/price-gap，M4 验收 |
| [T31](tasks/T31-m5-ritual-planner.md) | Cultist Ritual Planner | Wave 3 | `ritual_*`、ritual tables/tests/docs | optimize/recipe/lifecycle/history，M5 验收 |
| [T32](tasks/T32-m6-item-scanner.md) | Item Scanner CLI | Wave 3 | `scanner_*`、scanner tables/tests/docs | local image/correction/diagnostics，M6 验收 |
| [T40](tasks/T40-m7-integration-release.md) | CLI v1 总集成 | Wave 4 | 集成文件、打包和 M7 文档 | 全 parity、安装包、退役清单、M7 验收 |

## 并行设计原则

### 独占文件优先

并行 Agent 不应同时修改：

- `projects/cli/src/tarkov_optimizer_cli/cli.py`；
- `projects/cli/src/tarkov_optimizer_cli/migrations.py`；
- `projects/cli/pyproject.toml` 与 `uv.lock`；
- `docs/development/implementation-status.md`；
- `docs/migration/legacy-feature-parity.md`。

这些属于当前波次的集成负责人。功能 Agent 应新增模块内 service、command fragment、migration proposal 和测试；最终注册由 T23/T40 完成。若任务文件明确授予某个 Agent 独占权，则该波次其他 Agent不得触碰。

### 依赖只能从已发布 checkpoint 获取

- Wave 1 全部从 `PARALLEL_BASE_M3` 分支。
- Wave 2 只能从 Wave 1 集成后的 `M3_CORE_BASE` 分支。
- Wave 3 只能从 `M3_ACCEPTED_BASE` 分支。
- 禁止一个 Agent 临时读取另一个 Agent 未提交的 worktree 文件。
- 禁止通过复制文件在分支之间“同步”；使用 Git commit、merge/cherry-pick 和明确接口版本。

### 每个 Agent 都必须使用 Goal

每个 Prompt 都明确要求 Agent 创建一个只覆盖自己工作包的 Goal。Goal 的完成条件必须等于任务文件中的验收条件，不能把“写了一部分代码”重新定义为完成。若依赖不满足，应记录 blocker，不得扩大权限去修改其他工作包。

### 完成不等于已集成

功能分支状态分为：

- `ready-for-integration`：本分支测试、静态门禁和任务验收通过；
- `integrated`：集成分支已合并并通过交叉测试；
- `accepted`：对应里程碑全量门禁、性能、parity 和独立审查通过。

功能 Agent 只能声明第一种。只有 T23/T40 可以声明集成；只有验收文件有完整证据时才能把里程碑改为 Complete。

## 共用完成定义

每个工作包至少提供：

1. 对应 requirement/decision ID；
2. 独立实现的 typed contract；
3. 正常、缺失、非法、边界、重复调用测试；
4. hand-derived/approved golden 或独立 oracle；
5. mode、context、missing-value、deterministic ordering 检查；
6. 无 legacy import/复制的静态检查；
7. Ruff、format、mypy、focused pytest；
8. `git diff --check`；
9. 一到多个聚焦 commit；
10. `handoff/Txx-summary.md` 或任务文档规定的等价交接记录。

## Prompt 入口

所有 400 字以内的启动 Prompt 见 [`agent-prompts.md`](agent-prompts.md)。复制 Prompt 时必须保留任务 ID、文档路径、branch/worktree 要求和 Goal 要求。
