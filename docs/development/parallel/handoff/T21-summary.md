# T21 preset lifecycle handoff

日期：2026-09-29
状态：`ready-for-integration`（尚未 integrated/accepted；最终 CLI 注册属于 T23）

## Git identity

- task：T21 — M3 preset, reprice and substitute vertical slices
- base tag：`m3-core-base-20260929`（M3_CORE_BASE）
- peeled base commit：`f112dc23e7faf2fc80f2b00353df8a097cd351ac`
- branch：`codex/t21-m3-preset-lifecycle`
- worktree：`..\worktrees\t21-preset-lifecycle`
- implementation commit：`23b9f5f0374b68c0d5ef8028588182aac6fd61b1`
- tests commit：`78eb11abd0e420b014c71a50aceae38980fb278e`

## Owned files

Implementation:

- `projects/cli/src/tarkov_optimizer_cli/loadout_preset_service.py`
- `projects/cli/src/tarkov_optimizer_cli/loadout_reprice_service.py`
- `projects/cli/src/tarkov_optimizer_cli/loadout_substitute_service.py`
- `projects/cli/src/tarkov_optimizer_cli/loadout_preset_command.py`
- `projects/cli/src/tarkov_optimizer_cli/loadout_reprice_command.py`
- `projects/cli/src/tarkov_optimizer_cli/loadout_substitute_command.py`

Tests:

- `projects/cli/tests/test_loadout_preset_service.py`
- `projects/cli/tests/test_loadout_reprice_service.py`
- `projects/cli/tests/test_loadout_substitute_service.py`

No shared hot file, migration, dependency file, solver/result internals, or global status document was changed.

## Enforced lifecycle contracts

### `loadout preset`

- The evaluator must identify the current signed API `defaultPreset`; a custom or mismatched preset ID is rejected.
- Baseline identity is instance-based: `baseline_instance_ids`, duplicate-capable `baseline_item_ids`, and stable instance paths have equal cardinality.
- Path locks and subtree locks are expanded against the baseline and must remain present in `retained_instance_paths`.
- Final identity is expressed as unique `final_instance_ids`; duplicate item template IDs remain legal.
- Whole-preset direct acquisition is reported separately and is forbidden from entering incremental cost.
- Net upgrade cost is exactly `incremental_purchase_rub - removed_recovery_net_rub`; negative net cost is preserved rather than clamped.
- Frozen recovery allocations have unique instance/path identity; flea recovery requires positive advantage and obeys the requested item limit; missing quotes may contribute zero with a stable reason.
- Save/export occurs only after an independently produced, same-context, valid complete-tree `RevalidationOutcome` and a final `assert_current` snapshot check.

### `loadout reprice`

- Exactly one immutable result ID or explicit manual tree is accepted.
- A result source may be stale in catalog/economy generation, but mode/profile must match the target; the parent must be valid, remains immutable, and the child preserves its structure ID and budget.
- Evaluation and revalidation must agree on context, structure, cost, budget, complete-tree status, request, domain and application projection.
- Result input publishes `ResultSource.REPRICE` with the opened result as parent.
- Manual-tree input publishes `ResultSource.MANUAL_EDIT` without a parent.
- Only an explicit manual tree plus `--allow-violation-save` may publish `valid=false`, and the only allowed violation is a real positive `budget_exceeded` overage.
- Revalidation diagnostics are bound into the same persistence projection that is returned to the caller.

### `loadout substitute`

- The immutable parent may be stale in catalog/economy generation but must be valid and match mode/profile.
- Every candidate must declare complete-tree simulation, structural compatibility, selectable state, path changes, and stable rejection/conflict diagnostics.
- A rejected local-best candidate cannot be applied; the selected candidate must match the explicit `--apply` identity.
- Apply requires independent complete-tree revalidation and agreement on request, context, domain, cost, budget, structure and application projection.
- The child uses `ResultSource.SUBSTITUTE`, keeps the parent budget, requires a new structure ID, forbids violation-save, and preserves the source result as immutable parent.
- Enumeration never persists. Save/export without `--apply` is rejected.

## Manual-tree file schema

Schema identifier: `loadout.manual-tree.v1`. The file is strict UTF-8 JSON; unknown or missing fields fail closed.

```json
{
  "schema": "loadout.manual-tree.v1",
  "context": {
    "mode": "pve",
    "catalogRevision": "catalog-revision",
    "economyGeneration": "economy-generation",
    "profileRevision": "profile-revision-or-null",
    "rulesVersion": "loadout-v1"
  },
  "rootItemId": "weapon-template-id",
  "budgetMaxRUB": 150000,
  "nodes": [
    {
      "path": "weapon-template-id",
      "itemId": "weapon-template-id",
      "parentPath": null,
      "slotId": null,
      "occurrence": 0
    },
    {
      "path": "weapon-template-id/optic:optic-template-id@0",
      "itemId": "optic-template-id",
      "parentPath": "weapon-template-id",
      "slotId": "optic",
      "occurrence": 0
    }
  ]
}
```

Validation rules:

- `context` must exactly match the frozen target context, including mode, catalog, economy, profile and rules version.
- `nodes` is a nonempty array with unique stable paths, exactly one declared root, and complete parent closure.
- Root `parentPath`/`slotId` are both `null`; non-root values are both non-null stable strings.
- `occurrence` and optional `budgetMaxRUB` are nonnegative integers.
- Duplicate `itemId` values are legal; distinct instances are represented by distinct paths/occurrences.
- This schema is the sole route that can request a budget-violation save.

## Fragment API and argv examples

T23 registers the fragments under its shared `loadout` subparser:

```python
register_loadout_preset_parser(loadout_commands)
register_loadout_reprice_parser(loadout_commands)
register_loadout_substitute_parser(loadout_commands)
```

Each fragment also exposes a typed namespace mapper and dispatcher:

```python
preset_request_from_namespace(args)
dispatch_loadout_preset(args, preset_service, execution)

reprice_request_from_namespace(args)
dispatch_loadout_reprice(args, reprice_service, execution)

substitute_request_from_namespace(args)
dispatch_loadout_substitute(args, substitute_service, execution)
```

Representative argv:

```text
tarkov loadout preset --root gun --preset preset-official --mode pve \
  --profile-revision profile-1 --budget 60000 \
  --lock-path root/scope --lock-subtree root/rail \
  --flea-resale-item-limit 1 --save-key preset-20260929 \
  --export-json preset.json

tarkov loadout reprice --result <result-id> --mode pve \
  --profile-revision profile-1 --save-key reprice-20260929

tarkov loadout reprice --tree manual-tree.json --mode pve \
  --profile-revision profile-1 --allow-violation-save \
  --save-key manual-20260929

tarkov loadout substitute --result <result-id> \
  --target-path gun/optic:old-optic@0 \
  --candidate optic-balanced --candidate optic-local-best \
  --apply optic-balanced --mode pve --profile-revision profile-1 \
  --save-key substitute-20260929 --export-json substitute.json
```

Preset/reprice dispatchers return the standard `loadout.application-result.v1` mapping. Substitute returns that same application envelope and adds to `domain`:

```json
{
  "substituteCandidates": [
    {
      "candidateItemId": "optic-local-best",
      "structuralCompatible": false,
      "selectable": false,
      "fullTreeSimulated": true,
      "replacementPath": null,
      "pathChanges": [],
      "rejectionCodes": ["item_conflict"],
      "conflictPaths": ["gun/muzzle:muzzle-brake@0"]
    }
  ],
  "appliedCandidateId": null
}
```

## Exact T23 wiring

1. Register only the three parser fragments above in the T23-owned `cli.py`; T21 intentionally does not modify the shared parser or command router.
2. Build one `FrozenLoadoutSnapshotGateway` for explicit, network-free snapshot acquisition. Pass the same frozen snapshot and `ExecutionControl` through evaluation and revalidation.
3. Construct `LoadoutResultFacade.from_database(database)`. Use `LoadoutResultDeliveryAdapter` as the preset service `ResultDeliveryPort`; use the facade (or a thin signature-only adapter) as `LoadoutResultLifecyclePort` for reprice/substitute `open`, `save` and `save_and_export`.
4. Implement `PresetEvaluationPort` with the public T10/T12 APIs:
   - load `LoadoutPresetRepository` for the frozen root/context;
   - require repository `defaultPreset` identity to equal `PresetSpec.preset_id`;
   - call `hydrate_default_preset` and retain stable instance IDs, item IDs and paths;
   - translate path/subtree locks into the incremental production model;
   - project purchase routes and frozen recovery quotes, then call `ProductionApplicationSolverAdapter` in incremental mode with ordinary joint-preset acquisition disabled;
   - emit complete storage/domain facts, recovery allocation evidence, net cost and separate direct-acquisition status in `PresetLifecycleCandidate`.
5. Implement `PresetRevalidationPort` by rebuilding the final complete tree and calling `revalidate_fixed_loadout`; translate the public result to `RevalidationOutcome`. Do not reuse solver feasibility as revalidation evidence.
6. Implement `RepriceEvaluationPort` by hydrating either `FrozenLoadoutOpen` or `ManualTreeDocument`, preserving node structure, and rebuilding all routes, capacities, batches, recovery, attributes, costs and storage facts in the target snapshot. Use `REPRICE` plus parent for result input and `MANUAL_EDIT` without parent for tree input.
7. Implement `RepriceRevalidationPort` with an independent fixed-tree rebuild and return `FixedTreeRevalidationEvidence` containing exact context/structure/cost/budget/violations and diagnostics.
8. Implement `SubstituteEvaluationPort` by hydrating the opened full tree and calling `evaluate_substitutes`. Map every complete-tree simulation to `SubstituteCandidateView`; on apply, rebuild attributes/procurement/storage and create a `SUBSTITUTE` persistence request with the opened parent ID.
9. Implement `SubstituteRevalidationPort` with the same independent fixed-tree boundary used by reprice. It must validate the newly structured complete tree, not the target node in isolation.
10. Instantiate the services:

```python
preset_service = LoadoutPresetService(snapshot_gateway, preset_evaluator, preset_revalidator, delivery_adapter)
reprice_service = LoadoutRepriceService(snapshot_gateway, result_facade, reprice_evaluator, reprice_revalidator)
substitute_service = LoadoutSubstituteService(snapshot_gateway, result_facade, substitute_evaluator, substitute_revalidator)
```

11. Route `AppError` only through the existing T23 CLI boundary. Do not add hidden refresh/network behavior; data refresh remains an explicit user action.
12. Add T23 integration tests for real adapter wiring, SQLite rollback/idempotent export, parser routing and the public performance budget. Do not duplicate T21 policy in the router.

## Verification evidence

```text
focused T21 suite after final review:
78 passed in 0.65s
96% combined branch coverage for the six new implementation modules

adjacent preset/incremental/procurement/solver/revalidation/substitute/lifecycle suite:
399 passed in 56.40s

full project suite with branch coverage:
1167 passed in 852.24s
95.15% total branch coverage (required >=95%)

Ruff check src tests:
PASS

Ruff format --check src tests:
118 files already formatted

mypy --strict src tests:
Success: no issues found in 118 source files

uv lock --check:
Resolved 16 packages; no dependency change

M3 golden validator:
PASS: 9 M3 golden fixtures and manifest hashes independently recomputed

design validator:
PASS: links, 100 decisions, readiness, golden hashes, embedded Markdown

git diff --check:
PASS

clean-room reference scan of all T21 source/tests:
PASS; no legacy source/test, sys.path or importlib reference
```

The Windows checkout converts tracked JSON line endings to CRLF, so both hash validators were run against a disposable `git archive` copy whose golden JSON bytes were normalized to LF. No shared fixture was modified.

## Remaining integration boundary

- T21 supplies policy-enforcing orchestration and parser fragments, not concrete T23 composition-root adapters.
- T23 owns shared CLI registration, database/facade construction, real T10/T12 adapters, end-to-end parser tests and final performance acceptance.
- This branch is ready for integration, but it does not mark M3 complete.
