# T31 handoff — M5 Ritual Planner

## Integration state

- Phase: **ready for T40 integration**. This does not claim global M5 acceptance.
- Base: `M3_ACCEPTED_BASE` at
  `9d9b3169e53bcaf0280c7480be25939b26ff9478`.
- Branch: `codex/t31-m5-ritual`.
- Worktree: `.\_worktrees\t31-m5-ritual`.
- T31 changed only new `ritual_*` modules/assets, ritual tests/fixture, and M5/T31
  documentation. It did not edit `cli.py`, the central migration registry, Economy
  algorithms, Market/Scanner files, the parity matrix, or global status.
- No legacy or Cultist Circle implementation was read or reused.

## Commits

1. `d96fcf7` — `feat(ritual): implement M5 planner work package`
2. The documentation commit containing this handoff follows it on
   `codex/t31-m5-ritual`. T40 should enumerate and cherry-pick the exact range with:

   ```text
   git log --reverse --format=%H M3_ACCEPTED_BASE..codex/t31-m5-ritual
   ```

## Owned files

```text
projects/cli/src/tarkov_optimizer_cli/ritual_application.py
projects/cli/src/tarkov_optimizer_cli/ritual_assets/manifest.json
projects/cli/src/tarkov_optimizer_cli/ritual_assets/reviewed_rules_v1.json
projects/cli/src/tarkov_optimizer_cli/ritual_command.py
projects/cli/src/tarkov_optimizer_cli/ritual_domain.py
projects/cli/src/tarkov_optimizer_cli/ritual_presenter.py
projects/cli/src/tarkov_optimizer_cli/ritual_repository.py
projects/cli/src/tarkov_optimizer_cli/ritual_rules.py
projects/cli/src/tarkov_optimizer_cli/ritual_schema.py
projects/cli/src/tarkov_optimizer_cli/ritual_snapshot.py
projects/cli/src/tarkov_optimizer_cli/ritual_solver.py
projects/cli/tests/fixtures/ritual_m5_golden.json
projects/cli/tests/test_ritual_command.py
projects/cli/tests/test_ritual_persistence_application.py
projects/cli/tests/test_ritual_rules_solver.py
docs/development/m5-ritual-acceptance-draft.md
docs/development/parallel/handoff/T31-summary.md
```

## Public module fragments

```python
from tarkov_optimizer_cli.ritual_application import RitualApplicationService
from tarkov_optimizer_cli.ritual_command import dispatch_ritual_command, register_ritual_commands
from tarkov_optimizer_cli.ritual_presenter import render_ritual_result
from tarkov_optimizer_cli.ritual_schema import ritual_migration_sql
```

`ritual_migration_sql()` returns deterministic module SQL plus manifest-bound rule
inserts. `apply_ritual_schema()` exists for isolated tests only; T40 must place the
fragment inside one central migration and must not call this helper as an ad-hoc
startup migration.

## Exact T40 integration steps

1. Cherry-pick the T31 commits listed in the final delivery in their recorded order.
2. Import `ritual_migration_sql` into the central migration module. Allocate the
   next monotonic global schema version after the final T30/T32 ordering is known,
   and insert the returned SQL as exactly one migration step. Do not renumber or
   modify T31's module schema constant to impersonate the global version.
3. Exercise that central migration from every supported pre-integration schema
   version, from a fresh database, and on repeat startup. Prove atomic rollback for
   DDL/rule-hash conflict and preserve the normal backup/recovery contract.
4. In the root parser composition only, register the namespace:

   ```python
   register_ritual_commands(root_subparsers)
   ```

5. In the root composition/dispatch path, initialize the central database first,
   construct one service, and dispatch only the `ritual` namespace:

   ```python
   ritual_service = RitualApplicationService(DatabaseManager(args.db))
   payload = dispatch_ritual_command(args, ritual_service)
   rendered = render_ritual_result(payload, args.output)
   ```

   Route the returned mapping once. Do not rerun optimization, reward valuation, or
   history aggregation during formatting.
6. Extend central result show/export loading for `module="ritual"`. A saved Ritual
   plan publishes `result_id == plan_id`, `schema_version == 1`, an optional parent
   clone result, and summary keys `kind`, `mode`, and `contextIdentity`. The domain
   payload must be loaded from immutable `ritual_plans.payload_json`; do not rebuild
   it using current prices. Reuse the platform's existing JSON/Markdown export
   authorization and target-exists protections.
7. Keep all rule JSON package data in the wheel. The T31 wheel inspection confirms
   the current build includes both asset files; repeat this on the release artifact.
8. Add root CLI E2E tests for every route:

   ```text
   ritual optimize
   ritual recipe list|show|create-copy
   ritual start|complete|cancel
   ritual history
   ritual import --dry-run|--apply
   ritual clone --target-mode ...
   ```

   Verify stdout/stderr separation, JSON/human projection, exit codes, database
   override, and that no route performs a network request.
9. Update `docs/migration/legacy-feature-parity.md` and
   `docs/development/implementation-status.md` only after the integrated E2E,
   migration matrix, full coverage, static, golden, package, and clean-room checks
   pass. Record evidence rather than intention.

## Contracts T40 must preserve

- Modes are exactly PVE/PVP/PVPS with no fallback or cross-mode quote reuse.
- All persisted times explicitly represent UTC; money/base values are integers.
- Missing cost/reward evidence is not zero.
- `warning` rules require explicit confirmation; `retired` rules cannot optimize.
- The built-in candidate rule remains `unverified`; automatic Sacred Amulet logic
  remains disabled.
- `proven` is conditional on the frozen rules/evidence and complete bounded search.
- Plans, started-run inputs, and completed reward evidence are immutable.
- At most one run is active per mode; cancelled runs never acquire rewards.
- Clone copies structure only and reprices under target rules/Economy.
- Import is local JSON, dry-run/apply explicit, idempotent, and all-or-nothing.

## Acceptance evidence

```text
baseline existing suite (new ritual tests excluded)  1331 passed in 813.11s
focused ritual suite                                 104 passed in 164.10s
focused branch-aware coverage                        96%
200-candidate forward/reverse performance call       0.03s (limit 5s)
full project suite                                   1435 passed in 1472.44s
full project branch-aware coverage                   95.19% (required 95%)
strict mypy src tests                                PASS (144 source files)
full Ruff check/format                               PASS (145 files)
wheel build and ritual asset listing                 PASS
clean-room tests and forbidden-import scan           PASS
LF-normalized design and 9 M3 golden validators      PASS
git diff --check                                     PASS
```

On this Windows checkout, raw golden validators report inherited CRLF-versus-LF
hash mismatches. The pass above used a disposable archive with only newline
normalization; shared golden files and their manifest were not modified.

## Known limitations

- The candidate rule data has no approved external evidence URL and must not be
  described as game-accurate.
- Current-price reward revaluation is not implemented; immutable frozen valuation
  is implemented.
- T31 does not own recipe deletion because the assigned T31 command surface is
  `list|show|create-copy`; any expansion requires an approved contract update.
- Central CLI/migration/result-export wiring is deliberately absent until T40.
