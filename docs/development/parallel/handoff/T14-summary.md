# T14 M3 core integration handoff

日期：2026-09-29  
状态：`integrated` / `ready-for-wave-2`（M3 仍为 `In progress`）

## Git identity

- task：T14 — M3 core integration checkpoint
- base tag：`parallel-base-m3-20260928`
- peeled base commit：`adba7cd2d60f030c215b60575369e4622acc1b8b`
- branch：`codex/t14-m3-core-integration`
- verified code/test checkpoint：`dba082cad5d1c6111428069b71e2d7610973cdc9`
- M3 core tag：`m3-core-base-20260929`（annotated；最终 tag target 由创建后的 `git rev-parse m3-core-base-20260929^{}` 确认）

## Integrated branches and exact order

T10～T13 的 handoff 均先确认 `ready-for-integration`、同源于上述 peeled base，再按 ownership matrix 顺序 cherry-pick；Git 层没有文本冲突。

| Slice | Original branch tip | Original implementation commits | Integrated commits |
|---|---|---|---|
| T10 head taxonomy | `46aac32bcb1c4088c58b457d1214bf1d5fb29da0` | `a912049428667c5273adfce4c50e22cd19eda29e`, `c6b5016bf17026937d896cd23f4e8c748453e3b4` | `5b7ddb17e32fa89a1854220108c7b7cb468be086`, `0e296c66a283c686d690b2254257d85febbe713d` |
| T11 application core | `f817d2cb85f9f40bc45f219d35d96325fd33e623` | `bf0eb97c76eac71017fa091b05aa4147a7062899`, `db1d82ff0357905a62830f87a3f7a29400dfea91` | `5e0795fcf4124c969dcc9c39635111717603570d`, `2e5d764935dbe6ede6e221fd1c72b44786af4f3b` |
| T12 production solver | `992d205336b02602f66af076dfe59d36db7b1574` | `a00840cd75d92bc6a336f4ff3748324b37275ae5` | `b0c758d395ea0ac72edac5f39d9afc9b56b1f985` |
| T13 result lifecycle | `6494258242c0667e98246fa563d50e81d199b72d` | `4061dfd2f28c7deea3169f17efc76d7384dfe306` | `2e67e9e34ebcbd7e4188f62377632f1530e85533` |

各 slice 的 handoff commit 也一并保留在集成历史。T14 兼容/审查修复 commits 为：

- `d0dd49e50aa17dbd27353ac5383f79312265a17c` — application/solver/result/schema 首次接线；
- `f9100cf888146d3b7772ab9b88bfc7c847cc0d05` — 采购中断、原子交付、domain round-trip、sensitivity publication；
- `d80d8b09be89a5965973684bba2c747f9af2db97` — 幂等 delivery replay、identity 投影、schema v16、selected-solution proof gate；
- `dba082cad5d1c6111428069b71e2d7610973cdc9` — 复审反例与 schema-version 回归覆盖。

## Conflict and contract decisions

1. **Application envelope**：T11 的 `LoadoutApplicationService`、typed request/result、单一 absolute deadline、phase/progress/cancel 和 all-or-none `ResultDeliveryPort` 保持唯一语义；未创建竞争 envelope。
2. **Solver binding**：`ProductionOperationModel` 与 `ProductionApplicationSolverAdapter` 把 T12 full/incremental/sensitivity point solver 绑定到 T11 port，不重解释 proof state。结构 DFS 与联合采购 DFS 均轮询相同 deadline/stop token 并报告 search progress；超时按 incumbent 返回 `FEASIBLE/UNKNOWN`，显式取消返回 `CANCELLED`。
3. **Result binding**：canonicalizer 通过 domain 内明确的 typed storage fragment 产生 `LoadoutPersistenceRequest`；保存/重开保留完整 domain 和 audit request。business identity 单独投影掉 request `output` 以及 payload `elapsedMs`/`exports`，但 sealed JSON 仍保留这些字段。
4. **Delivery atomicity/idempotency**：`LoadoutResultDeliveryAdapter` 使用 caller-owned SQLite transaction、同目录 fsynced staging、hard-link publish 与失败补偿。schema v16 封存 idempotency key 对应的 targets/formats/SHA-256/bytes；同 key+同 effects 跨进程重放先验 hash/bytes 后返回原 receipt，effects 或内容变化失败关闭。
5. **Sensitivity publication**：partial run 只有在 `savePartial` 明确授权、至少一个 point 存在且 point 集与 independently-revalidated 集完全一致时才可保存。selected solution 必须携带 `RevalidatedSensitivitySelection`（point identity + `RevalidationOutcome`）；保存的是带 `sensitivitySelection` provenance 的新 complete selected-solution envelope，不静默改写原 partial run。
6. **Schema**：T10 taxonomy 使用 migration 14；result save idempotency 使用 migration 15；delivery receipts/exports 与四个 immutable triggers 使用 migration 16。升级链已验证 v1/v3/v4/v11/v12/v13/v15→v16，重复 initialize 不重复应用。
7. **Dependencies**：`pyproject.toml`、`uv.lock` 和依赖集合均未改变；不需要 lock 冲突决策。当前环境没有可调用的 `uv` 模块，因此没有执行无意义的 lock 重写。
8. **Scope**：没有实现或注册任何用户 `loadout` 命令；没有读取/依赖 `projects/legacy/src`；没有网络、GUI、HTTP、浏览器、热键或常驻进程。

## Public Wave 2 interfaces

```python
from tarkov_optimizer_cli.loadout_result_integration import (
    CanonicalLoadoutPersistenceProjector,
    LoadoutResultDeliveryAdapter,
    LoadoutResultPersistenceAdapter,
    RevalidatedSensitivitySelection,
    SensitivityResultPersistenceAdapter,
)
from tarkov_optimizer_cli.loadout_solver_integration import (
    ProductionApplicationSolverAdapter,
    ProductionOperationModel,
    ProductionSolveKind,
)
from tarkov_optimizer_cli.result_facade import LoadoutResultFacade
```

- T20/T21/T22 通过 `ProductionOperationModel` 明确选择 `FULL`、`INCREMENTAL` 或 `SENSITIVITY_POINT`，并把同一个 `ExecutionControl` 的 deadline/stop/progress 交给 `ProductionApplicationSolverAdapter`。
- T20/T21 的完整可行结果把 `LoadoutResultDeliveryAdapter` 作为 T11 `ResultDeliveryPort`；不要分别调用 save/export 来绕过事务边界。
- `LoadoutResultFacade.save_and_export(...)` 是 concrete atomic boundary；`save_in_transaction(...)`、delivery receipt methods 只供持有 `DatabaseManager.write_session()` transaction 的 adapter 使用。
- T22 用 `SensitivityResultPersistenceAdapter.save_run(...)` 保存完整/经授权 partial run；用 `save_selected_solution(..., evidence=RevalidatedSensitivitySelection(...))` 保存已独立重验的选中点。
- 公开 application result schema 仍为 `loadout.application-result.v1` / application schema version 1；SQLite head version 16 与该 envelope version 无关。

## Verification evidence

```text
Ruff check src tests: PASS
Ruff format --check src tests: 109 files already formatted
mypy --strict src tests: Success, 109 source files

full pytest with branch coverage:
1089 passed in 365.14s
0 failed / 0 skipped / 0 xfailed
95.09% total branch coverage (required >=95%)

schema/migration focused suite:
33 passed in 43.63s

design validator:
PASS: links, 100 decisions, readiness, golden hashes, embedded Markdown

M3 golden validator:
PASS: 9 M3 golden fixtures and manifest hashes independently recomputed

git diff --check: PASS
```

Focused suites after each merge were also green: T10 `115 passed`; T11 `164 passed`; T12+T11 `193 passed`; T13+application `186 passed`.

## Independent review

同一独立审查 Agent 先后提出并验证修复了采购 DFS 中断、缺少 concrete delivery、atomic rollback、sensitivity partial/selected save、identity 污染及 envelope round-trip 等 P1/P2。最终复审对 implementation commit `d80d8b09be89a5965973684bba2c747f9af2db97` 给出 **APPROVE**，未发现剩余或新增 P0/P1/P2；随后 `dba082c...` 只增加其反例覆盖和 schema-version 断言。

## Remaining scope

- T20/T21/T22 仍需从 `M3_CORE_BASE` 分别实现六个用户流 service/command fragments；
- T23 独占最终 `cli.py` 注册、真实 Catalog 性能、M3 E2E/parity/acceptance；
- M3 不能在此 checkpoint 标为 Complete。
