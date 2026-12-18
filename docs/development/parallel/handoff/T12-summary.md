# T12 production solver handoff

日期：2026-09-28
状态：`ready-for-integration`

## Git identity

- Base tag：`parallel-base-m3-20260928`
- Base commit：`adba7cd2d60f030c215b60575369e4622acc1b8b`
- Branch：`codex/t12-m3-production-solver`
- Worktree：`..\worktrees\t12-solver`
- 功能提交：`a00840c`（`feat(loadout): add production solver adapter`）

## Owned files changed

- `projects/cli/src/tarkov_optimizer_cli/loadout_model.py`
- `projects/cli/src/tarkov_optimizer_cli/loadout_solver_port.py`
- `projects/cli/src/tarkov_optimizer_cli/loadout_solver_adapter.py`
- `projects/cli/tests/test_loadout_production_solver.py`
- `projects/cli/tests/test_loadout_production_benchmark.py`
- `projects/cli/tests/fixtures/t12-production-solver-benchmark.json`
- 本交接文件

没有修改 `cli.py`、migration、Catalog publisher、application kernel、数据库/Result 模块、状态文档、
`pyproject.toml` 或 `uv.lock`。没有读取或引用 legacy 源码。

## Implemented contracts

### Reachable production model

- 从冻结 `LoadoutCatalogProjection` 递归投影根武器可达的 parent/path/slot/candidate 模型；
- 支持 required/optional slot、allowed/excluded、条件父件激活、item/category/slot conflict；
- 投影全局禁用和 Profile availability，最终 item id 唯一；
- full 与 defaultPreset incremental 分开；增量模型按实例复用已有物品，支持 path/subtree lock；
- 保留完整多路线选择、共享 capacity、唯一采购 batch 和 distinct supply instance；
- sensitivity-only official preset batch 可同时供给多个节点且只计价一次，普通 full/incremental 看不到该来源；
- 默认投影限制：深度 8、4,096 slots、65,536 candidate variants。触限分别记录稳定诊断。

`candidate_complete` 与 `procurement_complete` 独立。候选截断、路线前沿截断、缺价或缺路线不会被解释
成精确全局模型。`procurement_from_route_selection()` 要求调用方显式声明 route set 是否完整，不能只因
Economy 返回一个最低路线就推断联合容量前沿完整。

### Public solver port

`ProductionSolverPort` 提供：

```text
solve_full(...)
solve_incremental(...)
solve_sensitivity_point(...)
```

输入包含冻结 model、单一 `MonotonicDeadline`、`StopToken`、progress sink、版本化调用方约束和精确
千分位 recoil weight。输出固定为：

```text
OPTIMAL | FEASIBLE | INFEASIBLE | UNKNOWN | CANCELLED
solution (optional)
best_bound_micro
all_stages_optimal
candidate_complete / procurement_complete
diagnostics / explored_nodes / elapsed_ms
```

目标采用严格阶段：加权性能最大 → 未定价批次数最少 → 净成本最低 → 稳定结构/采购键。分数在
`score_scale=1_000_000` 上全整数比较，避免 log sensitivity 权重经过浮点比较。

### Proof, deadline and cancellation

- branch-and-bound 完整枚举剩余可行分支并使用安全性能上界剪枝；
- 只有 search 完成、candidate 完整、route/procurement 完整且选中批次全部定价时返回 `OPTIMAL`；
- 完整模型穷尽且无解才返回 `INFEASIBLE`；不完整模型无解返回 `UNKNOWN`；
- deadline 前已有 incumbent 返回 `FEASIBLE`，无 incumbent 返回 `UNKNOWN`；
- 显式取消返回 `CANCELLED`，即使内部已有 candidate 也不声称可发布最优结果；
- progress 发出 `model/search/proof` phase；所有子阶段消费同一个 absolute deadline。

现有 `loadout_solver.py::solve_from_zero` 和
`loadout_incremental_solver.py::solve_incremental` 未被修改，继续作为独立小图 oracle。

## Requirement-to-test evidence

| Contract | Independent evidence |
|---|---|
| R8-FR-001 full model、required child、冲突、capacity、budget | `test_reachable_projection_and_hand_calculated_golden`、budget-minus-one test |
| R1-FR-003 shared capacity / E-03 | golden shared route + generated differential graphs |
| R1-FR-005 missing value / E-02 | unpriced-without-budget、budget fail-closed、route completeness tests |
| R2-FR-005 strict performance and net budget | incremental 60,000 / 59,999 RUB hand calculation |
| R2-FR-006 path/subtree lock / L-05 | incremental locked-path infeasible test |
| R2-FR-004 recovery | trader missing quote + positive flea advantage allocation test |
| R3-FR-004 unique preset batch | one 85,000 RUB sensitivity batch versus 130,000 RUB independent routes |
| R3-FR-006 hard constraints | required/excluded/attributes/profile/disabled/conflict/capacity tests |
| R3-FR-007 deadline/cancel/partial / L-09 | pre-cancel, expired-before-incumbent, expired-after-incumbent tests |
| R3-FR-008 deterministic identity / L-10 | reversed model inputs and 40 seeded differential cases |
| Oracle independence | 40 generated small graphs compare exact item set, cost and score to `solve_from_zero` |

## Verification evidence

From `projects/cli/`, with `PYTHONPATH` pinned to this worktree's `src` so the main worktree's editable install cannot
mask the branch:

```text
ruff check --no-cache src tests
PASS

ruff format --check --no-cache src tests
PASS

mypy --no-incremental --strict src tests
PASS: 95 files

pytest -q --no-cov test_loadout_production_solver.py test_loadout_production_benchmark.py
66 passed in 3.50s

pytest -q (full project, branch coverage)
868 passed in 381.99s
0 skipped / 0 xfailed
95.19% total branch-aware coverage

validate_design_artifacts.py
PASS: links, 100 decisions, readiness, golden hashes, embedded Markdown

validate_m3_golden.py
PASS: 9 M3 golden fixtures and manifest hashes independently recomputed
```

The repository's Windows checkout converts the tracked golden JSON blobs from LF to CRLF, while the manifest hashes the
Git blob's LF bytes. Both documentation validators were therefore rerun against a disposable archive of `HEAD` with the
golden JSON restored to the manifest-specified LF byte representation; the tracked worktree was not modified.

## Published Catalog benchmark

The deterministic fixture is published through the real `CatalogRevisionPublisher`, then loaded through
`LoadoutCatalogRepository`; it is not a hand-constructed solver DTO benchmark.

```json
{
  "fixtureId": "T12-PRODUCTION-SOLVER-BENCHMARK-001",
  "publishedItemCount": 481,
  "slotCount": 20,
  "reachableCandidateCount": 480,
  "exploredNodes": 481,
  "projectionMs": 6.088,
  "solveMs": 4.659,
  "status": "OPTIMAL"
}
```

Configured gates are projection ≤ 3,000 ms, solve ≤ 3,000 ms and explored nodes ≤ 2,000 on the supported local
Windows/Python 3.12 machine. A test invocation including SQLite initialization, migration, Catalog staging/publication,
repository load, projection and solve completed in 4.31 seconds. The baseline contains no active real-user runtime
database, so this is a production-pipeline, high-cardinality representative published Catalog fixture rather than a live
player snapshot.

## Dependency decision

No external solver dependency was added. The implementation uses Python 3.12 standard-library branch-and-bound and
existing domain DTOs, so no package/network/license approval was required and `pyproject.toml`/`uv.lock` are unchanged.
An OR-Tools switch must remain a separate reviewed dependency decision; do not silently replace this adapter.

## Supported limits and known gaps

- Exact performance is evidence-backed for the committed benchmark shape; worst-case search remains exponential and is
  bounded operationally by the required absolute deadline, returning honest `FEASIBLE/UNKNOWN` rather than hanging or
  claiming proof.
- T11/T14 must supply complete non-dominated route fronts and sensitivity preset batch choices. If they can only supply a
  bounded route list, they must set `routes_complete=false`; T12 then intentionally cannot return `OPTIMAL`.
- The representative benchmark is not a live upstream gameplay Catalog snapshot because none is present in the baseline.
- T12 does not build an `InstallationTree`, perform final application revalidation, persist a result or expose a CLI.
  Those remain T11/T13/T20–T23 responsibilities.
- Ordinary full/incremental solve rejects sensitivity-only preset sources. This preserves the R3-FR-001 isolation rule.

## Integration instructions

1. Merge after T10 and T11 according to the Wave 1 order.
2. Adapt T11's reviewed application port to `ProductionSolverPort`; preserve T11 envelope semantics if names differ.
3. Populate `ProjectedItemProcurement` from one frozen Economy context and explicitly carry route-front completeness.
4. Add official preset `ProcurementChoice` rows only for sensitivity calls and give every retained preset instance a
   distinct `supplied_instance_id` under one stable batch.
5. Run focused T11/T12 tests after binding, then the full suite before merging T13.
6. T20–T22 must treat `all_stages_optimal`, `candidate_complete` and `procurement_complete` as proof gates, not display-only
   metadata.

No unresolved shared-file change request is required.
