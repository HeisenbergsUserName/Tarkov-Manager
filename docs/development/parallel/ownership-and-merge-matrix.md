# Ownership and merge matrix

This matrix is normative for parallel branches. “Own” means the Agent may edit the file/pattern; “read only” means it may import/inspect but must request an interface change rather than edit.

## Wave 0

| Task | Owns | Must not do |
|---|---|---|
| T00 | whole tree only for baseline/gate/doc accuracy | no new product feature, dependency or schema behavior |

No other task runs during Wave 0.

## Wave 1

| Task | Exclusive existing files | New file namespace | Read-only dependencies |
|---|---|---|---|
| T10 | `migrations.py`, `catalog_publisher.py`, `head_taxonomy_provider.py` and matching tests | `head_taxonomy_*` | Loadout head domain, shared application/result/solver |
| T11 | `loadout_snapshot.py`, `loadout_execution.py` and matching tests | `loadout_application*`, `loadout_request*`, `loadout_port*` | Catalog/Economy repositories, solver/result concrete adapters |
| T12 | current solver/oracle files only when needed | `loadout_model*`, `loadout_solver_port*`, `loadout_solver_adapter*` | application/result/Catalog publisher/CLI |
| T13 | `result_*`, `loadout_repository.py`, `loadout_lifecycle.py` and matching tests | `loadout_result_mapper*`, `loadout_presenter*`, `stored_loadout_hydrator*` | application/solver/Catalog/CLI/migrations |
| T14 | Wave 1 shared integration points after T10～T13 stop | integration fixes/tests and `M3_CORE_BASE` record | user-facing Loadout command services |

T12 alone may propose `pyproject.toml`/`uv.lock` changes in Wave 1, and only after its dependency decision gate. If it does so, the commit must contain no unrelated code and T23 must revalidate the lock.

## Wave 1 merge order

T14 owns the following order into `codex/t14-m3-core-integration`:

1. T10 schema/Catalog capability;
2. T11 shared application contract;
3. T12 solver implementation bound to T11 port;
4. T13 result adapter bound to T11 port;
5. conflict-fix commit owned by the integrator;
6. full verification and `M3_CORE_BASE` tag.

If T12/T13 public APIs do not match T11, preserve T11’s reviewed semantic contract and adapt concrete modules in an integration commit; do not silently fork the application envelope.

## Wave 2

| Task | Existing files it may repair | Required new namespace | Shared hot files are read-only |
|---|---|---|---|
| T20 | `loadout_head.py` only for proven defect | `loadout_head_service.py`, `loadout_optimize_service.py`, `loadout_head_command.py`, `loadout_optimize_command.py`, matching tests | `cli.py`, migrations, shared ports, solver/result internals |
| T21 | preset/incremental/operations/substitute/revalidation only for proven defect | `loadout_preset_service.py`, `loadout_reprice_service.py`, `loadout_substitute_service.py`, corresponding `*_command.py`, matching tests | same shared hot files |
| T22 | sensitivity domain/runner only for proven defect | `loadout_sensitivity_service.py`, `loadout_sensitivity_command.py`, matching tests | same shared hot files |
| T23 | all shared integration files after feature branches stop | integration tests, performance fixtures, M3 acceptance | no speculative feature rewrite |

Each Wave 2 command module exports parser-registration and dispatch functions but does not import or patch the monolithic root parser. T23 is the sole registrar.

## Wave 2 merge order

T20/T21/T22 are semantically parallel. T23 should merge the branch with the smallest public-interface diff first, then adapt the others in one integration commit. Run focused tests after every merge and the full suite only after all three are present.

## Wave 3

| Task | New code namespace | Module-owned schema fragment | Forbidden edits |
|---|---|---|---|
| T30 | `market_*` | `market_schema.py` or documented equivalent | central migrations/CLI, Economy/Loadout writers |
| T31 | `ritual_*` | `ritual_schema.py` | central migrations/CLI, Economy/Market writers |
| T32 | `scanner_*` | `scanner_schema.py` | central migrations/CLI, Catalog/Economy writers, desktop capture |

Each module may test its schema fragment through a task-owned helper, but T40 assigns final global schema versions and registration order. This prevents three branches from changing `SCHEMA_VERSION` concurrently.

## Wave 3/4 merge order

1. T30, T31 and T32 may be reviewed independently.
2. T40 chooses final migration versions and registers one fragment at a time with upgrade tests after each.
3. Register command fragments after schema succeeds.
4. Reconcile dependencies/lock after all module code is present.
5. Update status/parity only after full integration evidence.

## Shared-file change request

When a functional task needs a read-only file changed, its handoff must include:

```text
target file and symbol
reason and requirement ID
minimal proposed signature/schema change
compatibility impact
tests that fail without it
suggested integration patch
```

The task may add a failing contract test only if the branch documentation clearly marks it as integration-blocked; otherwise it should use a typed fake/adapter and leave the shared edit to the owner.
