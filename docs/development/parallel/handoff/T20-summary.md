# T20 M3 `loadout head` / `loadout optimize` handoff

日期：2026-09-29
状态：`ready-for-integration`（未接入 `cli.py`；M3 仍为 `In progress`）

## Git identity

- base tag：`m3-core-base-20260929`
- peeled base commit：`f112dc23e7faf2fc80f2b00353df8a097cd351ac`
- branch：`codex/t20-m3-head-optimize`
- implementation：`98114b6e61ac2e2cd979e842064201259a752b87`
- primary tests：`c4dc18646bd5074674d1d670d009cf13f6c39d11`
- defensive/coverage tests：`ce2af3396045f69eba53305876a4c1f585f094e1`

## Delivered fragments

- `loadout_head_service.py`
  - `build_head_operation_binding(taxonomy_provider)`；
  - 只消费 `HeadTaxonomyProvider` 已发布、带内容身份的 taxonomy；
  - 在冻结 Catalog/context 上递归求值，重载同一签署 taxonomy 独立重验；
  - read-only，不允许 save/export。
- `loadout_optimize_service.py`
  - `build_optimize_operation_binding(solver)`；
  - 将冻结 snapshot 投影为 `ProductionOperationModel(FULL)`，只调用 production solver；
  - required category 使用 production solver 的精确 OR 分解，共享同一个 deadline/stop token；
  - 输出 canonical tree、唯一 procurement ledger、proof state 和 T13 storage fragment；
  - delivery 前用冻结 context 对结构、冲突、路线、共享容量、预算、属性和显式约束做完整重验；
  - ordinary optimize 固定 `allow_joint_preset=False`。
- command fragments：
  - `register_loadout_head_command(...)` / `dispatch_loadout_head_command(...)`；
  - `register_loadout_optimize_command(...)` / `dispatch_loadout_optimize_command(...)`；
  - `render_head_result(...)` / `render_optimize_result(...)` 从同一个 immutable application result 投影 human/JSON。

未修改 `cli.py`、migration、共享 ports/solver/repository、依赖或全局状态文档；未读取或依赖
`projects/legacy/src`。

## Example argv and output

T23 接线后的 argv 形态：

```text
tarkov --format json --db tarkov.sqlite3 loadout head helmet-alpha --mode pve \
  --item face-shield-alpha --item shield-insert-alpha

tarkov --format json --db tarkov.sqlite3 loadout optimize gun-root --mode pve \
  --budget 90000 --require-category precision --save t20-example \
  --export-json optimized.json
```

`head` fixture 的稳定领域输出摘要：

```json
{
  "command": "head",
  "status": "OPTIMAL",
  "domain": {
    "compatible": true,
    "helmetId": "helmet-alpha",
    "requestedItemIds": ["face-shield-alpha", "shield-insert-alpha"],
    "resolvedItemIds": ["face-shield-alpha", "helmet-alpha", "shield-insert-alpha"],
    "attachmentChain": [
      {"depth": 1, "parentItemId": "helmet-alpha", "slotId": "face_shield", "itemId": "face-shield-alpha"},
      {"depth": 2, "parentItemId": "face-shield-alpha", "slotId": "shield_attachment", "itemId": "shield-insert-alpha"}
    ],
    "rejections": []
  }
}
```

`optimize` fixture 的稳定领域输出摘要：

```json
{
  "command": "optimize",
  "status": "OPTIMAL",
  "domain": {
    "feasible": true,
    "proof": {
      "status": "OPTIMAL",
      "allStagesOptimal": true,
      "candidateComplete": true,
      "procurementComplete": true,
      "bestBoundMicro": 67000000
    },
    "tree": {
      "rootItemId": "gun-root",
      "actualCostRUB": 90000,
      "attributes": {"ergonomics": 46000, "recoil": -7000},
      "items": [
        {"path": "gun-root", "itemId": "gun-root", "slotId": null},
        {"path": "gun-root/muzzle:muzzle-brake@0", "itemId": "muzzle-brake", "slotId": "muzzle"},
        {"path": "gun-root/optic:optic-precision@0", "itemId": "optic-precision", "slotId": "optic"}
      ]
    }
  }
}
```

实际完整 envelope 还包含 `contextIdentity`、solver solution、route evidence、唯一 batch/node ledger、
`persistence` 和 `exports`；JSON/human 均由同一冻结结果产生。

## Exact T23 wiring

1. 在 T23 独占的 parent parser 中建立 `loadout` subparsers，然后调用两个
   `register_loadout_*_command(...)`；T20 不注册全局 parser。
2. composition root 创建一次：
   - `FrozenLoadoutSnapshotGateway(database)`；
   - `RelationalHeadTaxonomyProvider(database)`；
   - `ProductionSolverAdapter()`；
   - `LoadoutResultDeliveryAdapter(LoadoutResultFacade.from_database(database))`。
3. 在共享 binding map 中加入：
   - `LoadoutCommand.HEAD: build_head_operation_binding(head_taxonomy_provider)`；
   - `LoadoutCommand.OPTIMIZE: build_optimize_operation_binding(production_solver)`；
   并与 T21/T22 bindings 一起构造唯一 `LoadoutApplicationService`。
4. `_dispatch` 只按 `args.loadout_command` 路由到相应 T20 dispatch fragment；不要在 CLI 重建模型、
   重算结果或分别调用 save/export。
5. 将 T23 的 stderr progress sink 注入 `progress_sink=`。command fragment 会创建一次
   `ExecutionControl`，同一 absolute deadline/stop token 贯穿 snapshot/model/solve/revalidate/deliver。
6. dispatch fragment 返回 application envelope dict，可直接交给现有全局 `_render_result`；若 T23
   采用 command-specific human presenter，则保留 typed result 并调用本任务的 `render_*_result`，不得二次求解。
7. `KeyboardInterrupt` 仍由全局 CLI 边界映射；`LoadoutApplicationError` 已在 fragment 中映射为
   带 `phaseCode/category/parameters` 的稳定 `AppError`。

## Verification evidence

```text
focused T20: 15 passed
shared loadout regressions: PASS
Ruff check src tests: PASS
Ruff format --check src tests: 114 files already formatted
mypy --strict src tests: Success, 114 source files

full pytest with branch coverage:
1104 passed in 571.39s
95.04% total branch coverage (required >=95%)

T20 module branch coverage:
head command 100%; head service 100%; optimize command 100%; optimize service 90%

design validator from LF-normalized disposable archive:
PASS: links, 100 decisions, readiness, golden hashes, embedded Markdown

M3 golden validator from LF-normalized disposable archive:
PASS: 9 M3 golden fixtures and manifest hashes independently recomputed
```

Windows checkout stores committed golden JSON with CRLF, so direct byte-hash validation reports false mismatches.
The successful runs used a disposable `git archive`, normalized only that archive's golden JSON to canonical LF,
ran both repository validators, then removed the verified temporary directory. No golden or manifest was edited.

Representative in-memory production fixture timing on this machine: 20 optimize executions in `24.075 ms`,
mean `1.204 ms` per run. This is a local hand-written production-model fixture observation, not the required real
Catalog benchmark; T23 still owns real Catalog performance acceptance.

## Acceptance coverage

- head golden, recursive chain, cycles/truncation/same-slot coverage (shared head suite), signed taxonomy incomplete,
  permutation determinism, explicit cancel and deadline；
- optimize golden, exact/minus-one budget, missing route, required category, cross-branch capacity, deterministic tie,
  snapshot drift, cancel, non-optimal honesty and fail-closed malformed projections；
- corruption proves full revalidation blocks delivery；
- real T13 adapter proves explicit save + JSON export are one atomic delivery boundary；
- command mapping covers human/JSON, invalid argv and stable application error projection。

## Remaining integration scope

- T23 owns `cli.py`, parent command registration, progress rendering, all six Wave 2 commands and real Catalog
  performance/E2E acceptance；
- this branch is ready to cherry-pick but is not integrated；
- M3 must not be marked Complete from this handoff alone。
