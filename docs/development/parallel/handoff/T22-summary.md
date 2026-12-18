# T22 handoff — M3 loadout sensitivity

## Integration state

- Phase: **Ready for T23 integration**. This does not claim M3 acceptance or completion.
- Base: `M3_CORE_BASE` / `m3-core-base-20260929` at
  `f112dc23e7faf2fc80f2b00353df8a097cd351ac`.
- Branch: `codex/t22-m3-sensitivity`.
- Worktree used for acceptance:
  `.\.pytest_t22_worktree`.
- No root CLI registration, migration, solver adapter, repository, parity matrix, or global status file was changed.
- No implementation from `projects/legacy/` was read, copied, imported, or used.

## Commits

1. `bc97bd55903ddad48124ddd3666d94373be91d82` —
   `feat(loadout): add sensitivity vertical slice`
2. `d8a0dff669b470e843ffe6c775e2170e8016543a` —
   `test(loadout): prove sensitivity partial boundaries`
3. `dd834b2725549e54d454a030c2914e5cb3880986` —
   `test(loadout): close sensitivity failure boundaries`

## Owned implementation

- `loadout_sensitivity_service.py`
  - T11 `OperationBinding` with `supports_partial=True` only for sensitivity;
  - full/incremental projection and point request composition;
  - T12 production point-solver composition without editing the solver adapter;
  - one frozen snapshot, deadline, stop token, and progress sink for the whole run;
  - point canonicalization and independent revalidation before publication;
  - normalized aggregate with point proof fields, solver-run summaries, stable solution
    deduplication, `changedFromPrevious`, structure-diff summaries, and weight scan proof fields;
  - explicit run save and selected-solution save through the T13 sensitivity persistence port.
- `loadout_sensitivity_command.py`
  - argparse registration fragment only; it does not import or mutate `cli.py`;
  - immutable argv-to-request mapping;
  - captures the absolute deadline before request preparation;
  - explicit save flags and stable point selector parsing.
- `loadout_sensitivity_runner.py`
  - default/custom `c+1` hard-budget rows;
  - fixed 101-cell logical weight domain with cached adaptive monotone boundary search;
  - earliest cumulative 5,000-milli ergonomics boundaries;
  - OPTIMAL/complete-proof/independent-revalidation boundary gate;
  - deadline, explicit cancellation, and Ctrl+C reason preservation;
  - negative incremental net costs and point-specific costs without corrupting structural
    solution identity.

## Contract details

### Full and incremental modes

- `OptimizeSpec` produces `buildMode=full` and reads `purchaseCostRUB`.
- `PresetSpec` produces `buildMode=incremental` and reads signed `netCostRUB`.
- Every point forces `allow_unpriced=False` and enables sensitivity-only
  `allow_joint_preset=True`.
- Point canonical payloads, including their unique procurement-batch ledger, are retained
  for revalidation and selected-solution save. Repeated structure IDs do not delete point
  rows and do not include point-specific cost in structural identity.

### Budget and recoil-weight axes

- Default budget axis is seven points (`c=6`); custom `c` remains request-validated to
  `1..20`, including repeated integer coordinates. Repeated coordinates share one cached
  solve while retaining every ordinal row.
- The recoil-weight logical domain is always 101 cells (`-5.0..5.0`, step `0.1`).
- Output separates `gridPointCount`, `evaluatedPointCount`,
  `searchMethod=adaptive_monotone_boundary_v1`, `scanCompleted`, and
  `boundariesProven`.
- Start, current, end, earliest 5-point-drop, and continuity-anchor roles are explicit.
- FEASIBLE, UNKNOWN, incomplete procurement, truncated candidates, failed revalidation,
  and observed monotonicity conflicts never establish an exact boundary.

### Terminal and persistence semantics

- A complete proof returns `terminalState=complete`.
- Deadline after at least one approved point returns `partial_timeout` and an honest partial.
- explicit cancel or Ctrl+C after at least one approved point returns `cancelled` and an
  honest partial.
- A partial with no approved point fails with
  `loadout_sensitivity_partial_requires_approved_point` instead of publishing an empty or
  unvalidated result.
- Analysis never implicitly writes. A partial run or selected point requires
  `save_partial=True`; CLI exposure is `--save-partial` together with `--save-run` or
  `--save-selected`.

## Argv contract for T23

Full, both axes:

```text
tarkov loadout sensitivity weapon-1 --mode pve --build-mode full --budget-max-rub 300000 --axis both --budget-boundary-count 6 --current-log-position 0.0 --time-limit-seconds 120
```

Incremental, budget axis, locked official preset:

```text
tarkov loadout sensitivity weapon-1 --mode pvps --build-mode incremental --preset-id preset-1 --axis budget --locked-path root/slot-a --flea-resale-item-limit 2 --time-limit-seconds 120
```

Explicit partial-run and selected-solution publication:

```text
tarkov loadout sensitivity weapon-1 --mode pve --build-mode full --save-run --save-partial --save-selected recoil_weight:-10 --selected-idempotency-key sensitivity-selection-001
```

The fragment also owns:

- mutually exclusive `--profile-id` / `--profile-revision-id`;
- `--axis both|budget|weight`;
- repeatable required/excluded item/category options;
- incremental lock/subtree and recovery options;
- canonical selectors `budget:N` and `recoil_weight:N`.

Global human/JSON output selection is intentionally absent from this fragment and remains
T23-owned.

## Output and progress contract

Representative successful projection:

```json
{
  "command": "sensitivity",
  "status": "OPTIMAL",
  "partial": false,
  "domain": {
    "contract": "loadout.sensitivity.v1",
    "terminalState": "complete",
    "buildMode": "full",
    "approvedPointCount": 10,
    "budgetSensitivity": {"pointCount": 7},
    "recoilWeightSensitivity": {
      "gridPointCount": 101,
      "evaluatedPointCount": 3,
      "searchMethod": "adaptive_monotone_boundary_v1",
      "scanCompleted": 101,
      "boundariesProven": true
    }
  },
  "explicitSaves": {"run": null, "selected": null}
}
```

The public phase sequence is:

```text
validate -> snapshot -> model -> solve -> canonical_result -> revalidate -> deliver -> complete
```

During `solve`, the same progress sink also receives point probes with messages
`sensitivity.budget.point` or `sensitivity.recoil_weight.point`, followed by
`sensitivity.complete` or `sensitivity.partial`. T23 should render progress only to stderr;
the frozen final projection goes to stdout.

## Exit mapping for T23

| Outcome | Exit |
|---|---:|
| Complete result | 0 |
| Supported partial with at least one approved point | 0 |
| argparse/cross-argument/request validation | 2 |
| Snapshot/catalog/economy data unavailable | 3 |
| External solver/persistence unavailable | 4 |
| Deadline, cancel, no approved partial, drift, or save authorization conflict | 5 |
| Internal contract violation | 10 |

`LoadoutApplicationError` already exposes `exit_code`, `phase`, and `to_dict()`. The command
fragment intentionally lets it propagate. T23 must map `ValueError` raised by argv planning
to validation exit 2 and must not rewrite supported partial results to exit 5.

## Exact T23 wiring

1. Cherry-pick the three commits above after the reviewed T20/T21 commits.
2. In T23's root parser only:

   ```python
   from tarkov_optimizer_cli.loadout_sensitivity_command import (
       execute_loadout_sensitivity_command,
       register_loadout_sensitivity_parser,
   )

   loadout_subparsers = loadout_parser.add_subparsers(
       dest="loadout_action",
       required=True,
   )
   register_loadout_sensitivity_parser(loadout_subparsers)
   ```

3. Build the T22 binding with the production projection from T20/T21 and the same point
   canonicalizer/revalidator used by optimize/preset:

   ```python
   sensitivity_binding = create_sensitivity_binding(
       sensitivity_projector,
       production_application_solver_adapter,
       point_canonicalizer,
       point_revalidator,
   )
   bindings[LoadoutCommand.SENSITIVITY] = sensitivity_binding
   ```

   The projector must return `SensitivityProjection` and may use
   `current_slider_index_from_snapshot()` for the versioned current log cell. Do not create a
   second snapshot or deadline in the projector or solver adapter.

4. Compose the public service only after all six T11 bindings exist:

   ```python
   application = LoadoutApplicationService(snapshot_gateway, bindings, delivery)
   sensitivity = LoadoutSensitivityService(
       application,
       SensitivityResultPersistenceAdapter(loadout_repository, result_facade),
   )
   ```

5. Dispatch only when `args.loadout_action == "sensitivity"`:

   ```python
   result = execute_loadout_sensitivity_command(
       args,
       sensitivity,
       progress_sink=stderr_progress_sink,
   )
   payload = result.to_dict()
   ```

   Project `payload` once into the requested human or JSON stdout format. Do not rerun the
   analysis for formatting, export, selection, or save.

## Acceptance evidence

- T22 focused contract/golden/counterexample tests:

  ```text
  83 passed
  service 97%, runner 96%, command 96% branch-aware coverage
  ```

- T11/T12/T13 relevant integration set before the final coverage pass:

  ```text
  122 passed in 43.41s
  ```

- Full project acceptance after the final tests:

  ```text
  1139 passed in 870.33s (0:14:30)
  total branch-aware coverage 95.13%
  Required test coverage of 95% reached
  ```

- Static gates:

  ```text
  ruff check .                    PASS
  ruff format --check .           PASS (114 files already formatted)
  mypy --strict src               PASS (60 source files)
  git diff --check                PASS
  ```

- T22 official fixture validators:

  ```text
  validate_joint()                PASS
  validate_budget()               PASS
  validate_weight()               PASS
  ```

- The aggregate `validate_m3_golden.py` currently stops in `validate_manifest()` on an
  inherited, untouched core fixture mismatch:

  ```text
  m3-loadout-core-small-graph.json
  manifest: 8557a2ef91919d7e88b17767e9a15d882344c1125e1dd657e2d7704c80b39eab
  actual:   3377f6dd73eec187a10444536a43efe75f59937b3176ece0a6bfbd92990a870a
  ```

  The same mismatch reproduces from a disposable LF-normalized `git archive`, so it is not
  only a CRLF checkout artifact. Neither that fixture nor the manifest is modified by T22.
  T23 must reconcile this shared baseline issue before claiming aggregate M3 golden acceptance.

## T23 revalidation checklist

- Re-run the three T22 fixture validators and the aggregate validator after shared golden
  reconciliation.
- Run real production projector + solver + canonicalizer + revalidator E2E for full and
  incremental modes; T22 tests use public-port fakes to isolate orchestration contracts.
- Confirm stdout/stderr separation and the exit table through the actual root CLI.
- Re-run result parent/child rollback and selected-solution persistence with the final T23
  composition root.
- Do not mark M3 complete until the T23 acceptance task's performance, migration, parity,
  independent review, and all-six-command obligations are also satisfied.
