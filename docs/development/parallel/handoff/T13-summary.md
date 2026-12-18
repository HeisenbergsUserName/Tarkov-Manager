# T13 result lifecycle handoff

日期：2026-09-28
状态：`ready-for-integration`（尚未 integrated/accepted）

## Git identity

- task：T13 — M3 result lifecycle, presentation and export
- base tag：`parallel-base-m3-20260928`
- base commit：`adba7cd2d60f030c215b60575369e4622acc1b8b`
- branch：`codex/t13-m3-result-lifecycle`
- worktree：`..\worktrees\t13-result`
- implementation commit：`4061dfd2f28c7deea3169f17efc76d7384dfe306`

## Contracts implemented

This slice implements A-04, L-03, P-04, P-08, P-11, R7-FR-006 and R8-FR-003/004 within T13 ownership:

- one public canonical Loadout identity is used by the mapper and repository;
- Loadout domain rows, children, seal and `platform_results` index publish in one transaction;
- a complete explicit application result is normalized, persisted and hydrated without recomputation;
- parent chain, schema, mode, profile, plan, context, seal and index/domain timestamps fail closed;
- old rows remain immutable and readable through generic `ResultQueryService`; rows without the new application contract are not guessed into a typed application result;
- reprice preserves structure and creates a child; substitute/derive require an explicit new structure and create a child;
- stale and invalid results open as frozen read-only projections;
- human, JSON and Markdown use one verified `ResultView` source;
- export uses a same-directory fsynced temporary file plus atomic hard-link creation, never overwriting an existing target, and returns SHA-256/byte count;
- result publication and export are deterministic under reordered maps/records and concurrent duplicate calls.

## Public adapter API

```python
from tarkov_optimizer_cli.loadout_result_mapper import LoadoutPersistenceRequest
from tarkov_optimizer_cli.result_export import ResultExportFormat
from tarkov_optimizer_cli.result_facade import LoadoutResultFacade

facade = LoadoutResultFacade.from_database(database)
opened = facade.save(complete_result_request)
opened = facade.open(result_id, target_context=context)
presentation = facade.present(result_id)
receipt = facade.export(result_id, output_path, output_format=ResultExportFormat.JSON)
```

Key types and functions:

- `LoadoutPersistenceRequest`: complete producer-owned input; there is no process-global current result.
- `LoadoutResultMapper.prepare(request, parent=...)`: lifecycle policy plus canonical storage draft.
- `canonical_loadout_result_identity(draft)` and `LoadoutResultRepository.result_identity(draft)`: identical public identity contract.
- `LoadoutResultFacade.save/open/present/export`: application-facing persistence boundary.
- `StoredLoadoutHydrator.hydrate(stored, target_context=...)`: frozen application envelope plus explicit open status.
- `FrozenLoadoutApplicationResult.to_dict()` / `FrozenLoadoutOpen.to_dict()`: detached JSON-safe envelope.
- `LoadoutResultPresenter.present(view)`: same-source human/JSON/Markdown strings.
- `ResultQueryService.list/show`: validates supported routing, domain row, timestamps and complete parent chain.

The payload stored in `loadout_results.payload_json` has this versioned shape:

```json
{
  "contract": "loadout.application-result.v1",
  "command": "loadout optimize",
  "status": "OPTIMAL",
  "networkRequested": false,
  "elapsedMs": 25,
  "partial": false,
  "incompleteReasons": [],
  "warnings": [],
  "diagnostics": {},
  "exports": [],
  "domain": {},
  "lifecycle": {
    "source": "optimize",
    "structureId": "stable-structure-id",
    "budgetMaxRUB": 150000,
    "actualCostRUB": 140000,
    "completeTree": true,
    "allowViolationSave": false,
    "overageRUB": 0
  }
}
```

`resultId` is not embedded in the hashed payload, avoiding a self-referential identity. Hydration adds `persistence{requested,saved,resultId,parentResultId}` from the sealed repository record.

## Migration recommendation for T23

No schema change is required for T13. Schema v13 already stores the versioned application envelope in canonical `payload_json`, the immutable parent link, child tables, seals and the platform routing row. `result export` must remain file-only and must not insert `platform_artifacts` merely to record a receipt.

Optional defense-in-depth proposal for the integration migration owner:

```sql
CREATE TRIGGER loadout_result_parent_profile_guard
BEFORE INSERT ON loadout_results
WHEN NEW.parent_result_id IS NOT NULL AND EXISTS (
    SELECT 1 FROM loadout_results AS parent
    WHERE parent.result_id = NEW.parent_result_id
      AND parent.profile_revision_id IS NOT NEW.profile_revision_id
) BEGIN
    SELECT RAISE(ABORT, 'loadout_parent_profile_mismatch');
END;
```

The repository already enforces this contract before insert and again on read. Adding the trigger is optional redundant storage hardening, not a prerequisite for merging T13. T13 did not edit `migrations.py`.

## Integration instructions

1. Merge after T10, T11 and T12 as required by the ownership matrix.
2. Preserve T11's reviewed application envelope names. If its concrete DTO differs, add a T14 adapter that builds `LoadoutPersistenceRequest`; do not fork either semantic contract.
3. T20/T21/T22 should call `facade.save(...)` only after independent full-tree revalidation and only when `persistence.requested` is true.
4. Use `ResultSource.OPTIMIZE`/`MANUAL_EDIT` for initial saves, `REPRICE` for fixed-structure price children, and `SUBSTITUTE`/`DERIVE` for explicit structural children.
5. Pass the exact frozen `ComputationContext` used by the producer. `open` always requires an explicit target context so stale results cannot silently claim current validity.
6. Use `facade.present` or the verified `ResultView` for terminal projection. Use `facade.export` for explicit artifact output; global terminal format and artifact format remain separate.
7. Keep `cli.py`, migration registration and command wiring in T23 ownership.

## Verification evidence

All pytest commands explicitly placed this worktree's `projects/cli/src` first in `PYTHONPATH`; the shared baseline virtual environment is an editable install of another worktree.

```text
focused result/lifecycle suite:
106 passed in 51.51s

post-substitute facade/service/export suite:
59 passed in 31.36s

Ruff check src tests:
PASS

Ruff format --check src tests:
95 files already formatted

mypy --no-incremental --strict src tests:
Success: no issues found in 95 source files

full pytest with branch coverage:
847 passed in 384.96s
0 failed / 0 skipped / 0 xfailed
95.03% total branch coverage (required 95%)

focused new presenter/mapper/facade/hydrator/export coverage:
44 passed in 36.07s
97% combined branch coverage
```

Clean-room and scope checks:

- no `projects/legacy/src` reference in CLI source/tests;
- no CLI, migration, solver, Catalog, dependency or lockfile edit;
- `git diff --check` passes;
- no WebUI/browser verification applies to this CLI-only slice.

## Known limitations

- Generic pre-contract Loadout rows remain readable/exportable through `ResultQueryService`, but `StoredLoadoutHydrator` refuses to invent missing application-envelope fields. They require an explicit revalidation/derivation use case to become a new typed result.
- T13 does not register `result save` or Loadout commands; producer integration remains T14/T20-T23 work.
- The optional database trigger above is not included because T13 does not own migrations.
