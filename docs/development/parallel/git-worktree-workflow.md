# Git and worktree workflow for parallel Agents

## 1. 当前事实

- 当前分支：`main`。
- 当前旧 `HEAD`：`04b3a494373f`。
- `docs/` 与 `projects/cli/` 的 tracked file 数均为 0。
- `projects/legacy/` 也尚未跟踪，根目录存在移动前文件的删除状态。
- 因此旧 `HEAD` 不能作为并行开发基线。

## 2. T00 建立基线

T00 必须先：

1. 核对 `repository-layout.md`、move manifest、M0～M2 acceptance 和当前 handoff；
2. 确认没有丢失用户资源，没有把 `.venv`、runtime output、外部 checkout 或测试临时目录加入 Git；
3. 修复当前 format/mypy 门禁；
4. 重跑完整测试和设计验证；
5. 只按审核后的路径白名单 stage；禁止未经检查的 `git add -A`；
6. 创建一个完整、可复现的 baseline commit；
7. 记录其完整 SHA-256 commit ID，并建立 annotated tag，例如 `parallel-base-m3-20260928`。

除非用户明确要求，T00 不推送 remote、不开 PR、不删除旧文件之外的任何内容。

## 3. 分支与 worktree 命名

分支使用 `codex/` 前缀：

```text
codex/t00-baseline
codex/t10-m3-head-taxonomy
codex/t11-m3-application-kernel
codex/t12-m3-production-solver
codex/t13-m3-result-lifecycle
codex/t14-m3-core-integration
codex/t20-m3-head-optimize
codex/t21-m3-preset-lifecycle
codex/t22-m3-sensitivity
codex/t23-m3-integration
codex/t30-m4-market
codex/t31-m5-ritual
codex/t32-m6-scanner
codex/t40-m7-release
```

建议 worktree 放在仓库外的同级目录，避免被主仓库枚举：

```powershell
git worktree add "..\worktrees\t10-head" -b codex/t10-m3-head-taxonomy parallel-base-m3-20260928
```

路径和 tag 只是示例；必须用 T00 实际记录的 baseline。不要从会继续移动的 `main` 模糊分支点启动 Wave 1。

## 4. 波次 checkpoint

### Wave 1

T10～T13 从同一个 `PARALLEL_BASE_M3` 开始。完成后启动 T14，创建 `codex/t14-m3-core-integration`，按 T10→T11→T12→T13 或审查确认的依赖顺序 cherry-pick/merge，解决共享合同而不改写功能分支历史。全量验证和独立审查通过后打 `m3-core-base-*` tag。

### Wave 2

T20～T22 从同一个 `M3_CORE_BASE` 开始。T23 从该 checkpoint 建立集成分支并合并三个纵切片，独占修改 `cli.py`、正式 migration 注册、README/status/parity 和 M3 acceptance。

### Wave 3

T30～T32 只能从已验收的 `M3_ACCEPTED_BASE` 开始。它们各自提交模块源码、测试、migration fragment 和 command fragment；共享注册由 T40 处理，或由预先批准的无冲突扩展机制处理。

## 5. 文件所有权与冲突规则

- 任务文件的“独占写入”是强约束。
- 发现必须修改其他任务拥有的文件时，先在交接记录中提出接口变更，不要直接编辑。
- `cli.py`、`migrations.py`、`implementation-status.md`、parity matrix 默认由当前波次集成 Agent 所有。
- 功能 Agent 可新增 `*_command.py` 或 migration proposal，但不自行注册到共享热点。
- 不复制另一个 worktree 的文件；通过 commit 合并。
- 不使用 `git reset --hard`、`git checkout --` 或批量 clean 处理冲突。

## 6. Commit 纪律

每个 Agent：

1. 开始前记录 `git rev-parse HEAD`、branch、worktree path；
2. 只修改任务范围；
3. 每个 commit 保持一个可解释目的；
4. 使用精确路径 `git add <paths>`，不盲目 `git add -A`；
5. commit 前执行 focused tests、静态门禁和 `git diff --check`；
6. 不 amend 已交付给集成者的 commit，不 force-push；
7. 最终提供 commit SHA 列表、测试命令/结果、已知限制和集成顺序。

推荐 commit 结构：

```text
feat(domain): add typed contract
feat(domain): implement repository/service
test(domain): add boundary and golden coverage
docs(domain): record integration handoff
```

## 7. Agent Goal

每个 Agent 必须在自己的 chat 中创建一个 Goal，objective 使用任务文档“目标”与“完成定义”的完整语义。不要设置 token budget，除非用户另有明确要求。只有本工作包全部完成并验证时才能把 Goal 标记 complete；依赖未满足时保持 active，并按 Goal blocked 规则处理。

## 8. 交付格式

每个功能分支应新增或更新自己的交接记录，至少包含：

```text
task ID
base commit
branch/worktree
commits
owned files changed
contracts implemented
commands/tests run and exact results
coverage relevant to the module
known limitations
integration instructions
unresolved decisions/blockers
```

集成者必须从 Git diff 和测试重新验证，不能只相信 Agent 的文字摘要。
