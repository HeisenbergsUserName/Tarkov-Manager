# T11 Loadout application kernel handoff

Date: 2026-09-28
Status: ready-for-integration

## Git scope

- Task: `T11-m3-application-kernel`
- Base checkpoint: annotated tag `parallel-base-m3-20260928`
- Base commit: `adba7cd2d60f030c215b60575369e4622acc1b8b`
- Branch: `codex/t11-m3-application-kernel`
- Worktree: `..\worktrees\t11-application-kernel`
- Commits:
  - `bf0eb97c76eac71017fa091b05aa4147a7062899` — `feat(loadout): add typed application kernel`
  - `db1d82ff0357905a62830f87a3f7a29400dfea91` — `test(loadout): verify application kernel contracts`

The handoff-document commit is intentionally not listed inside its own content; use the branch tip when integrating it.

## Owned files changed

- Added `projects/cli/src/tarkov_optimizer_cli/loadout_requests.py`.
- Added `projects/cli/src/tarkov_optimizer_cli/loadout_ports.py`.
- Added `projects/cli/src/tarkov_optimizer_cli/loadout_application.py`.
- Extended `projects/cli/src/tarkov_optimizer_cli/loadout_snapshot.py`.
- Extended `projects/cli/src/tarkov_optimizer_cli/loadout_execution.py`.
- Added `projects/cli/tests/test_loadout_application.py`.
- Added `projects/cli/tests/test_loadout_contracts.py`.
- Extended `projects/cli/tests/test_loadout_snapshot.py`.
- Added this task-local handoff only.

No CLI, SQL/migration, Catalog publisher, production solver, concrete Result repository/export, dependency, lock file, milestone-status or parity file was modified. No legacy source or legacy test implementation was read or reused.

## Contracts implemented

The kernel enforces this order for every command:

```text
validate
→ freeze one snapshot
→ build one context-bound model
→ solve/evaluate with the original deadline, stop token and progress sink
→ canonicalize
→ independent revalidation against the same snapshot
→ assert the snapshot is still current
→ optional atomic delivery
```

Ordinary cancellation/deadline/unknown solver outcomes stop before canonicalization and publish nothing. Only `sensitivity` may set `supportsPartial=true`; such a partial still requires a payload, explicit incomplete reasons, canonicalization, independent revalidation and freshness checking before it can be returned or explicitly delivered.

`networkRequested` is hard-coded to `false`. There is no current-result token or cross-process mutable state. Reprice and substitute requests name their source result explicitly; every database save has an explicit idempotency key and every file export has an explicit format and target.

## Exact public Python API

### Requests

From `tarkov_optimizer_cli.loadout_requests`:

- Enums: `LoadoutCommand`, `ExportFormat`, `FleaPriceBasis`.
- Shared values: `SaveRequest`, `ExportRequest`, `OutputOptions`, `AttributeConstraint`, `LoadoutConstraints`.
- Operation specifications: `OptimizeSpec`, `PresetSpec`, `RecoveryPolicy`, `SensitivityAnalysis`.
- Six frozen requests: `OptimizeRequest`, `PresetRequest`, `RepriceRequest`, `SubstituteRequest`, `SensitivityRequest`, `HeadRequest`.
- Union/helper: `LoadoutApplicationRequest`, `request_command()`.

Set-like request values are normalized and duplicate-rejected. All request projections returned by `to_dict()` are detached JSON-safe objects.

### Snapshot and execution

From `tarkov_optimizer_cli.loadout_snapshot`:

- `SnapshotCapabilityProfile`
- `SnapshotSelector`
- `FrozenLoadoutSnapshot` with `context_identity`
- `FrozenLoadoutSnapshotGateway.freeze(selector)`
- `FrozenLoadoutSnapshotGateway.assert_current(snapshot)`

From `tarkov_optimizer_cli.loadout_execution`:

- Application phases: `validate`, `snapshot`, `model`, `solve`, `canonical_result`, `revalidate`, `deliver`, `complete`.
- `APPLICATION_PHASE_SEQUENCE`
- `ProgressSink.emit(ProgressSnapshot)` and `NullProgressSink`
- `ExecutionControl.start(..., progress_sink=...)`, `ExecutionControl.report(...)`
- Existing `MonotonicDeadline` and `StopToken`; `MonotonicDeadline.elapsed_milliseconds()` was added.

Existing `prepare`, `solve` and `package` phases remain available for current domain runners.

### Ports and transport DTOs

From `tarkov_optimizer_cli.loadout_ports`:

- Immutable JSON/error types: `FrozenJsonObject`, `ApplicationDiagnostic`, `PortErrorCategory`, `LoadoutPortError`.
- Model/solver types: `OperationModel`, `SolverStatus`, `SolverOutcome`.
- Canonical/revalidation types: `CanonicalResult`, `RevalidationOutcome`.
- Delivery types: `DeliveryCandidate`, `PersistenceReceipt`, `ExportReceipt`, `DeliveryReceipt`.
- Protocols: `LoadoutSnapshotPort`, `RequestValidatorPort`, `LoadoutModelPort`, `LoadoutSolverPort`, `CanonicalResultPort`, `RevalidationPort`, `ResultPersistencePort`, `ResultExportPort`, `ResultDeliveryPort`.

`LoadoutSolverPort.solve()` receives the projected `OperationModel` plus the same `MonotonicDeadline`, `StopToken` and `ProgressSink` owned by the outer command. Its status set is exactly `OPTIMAL | FEASIBLE | INFEASIBLE | UNKNOWN | CANCELLED`, with best bound and proof-completeness fields.

`ResultDeliveryPort.deliver()` is the kernel-facing all-or-none boundary for explicit save plus zero or more exports. The lower-level persistence and export protocols are public for T13 adapters, but the kernel deliberately does not sequence them independently because that could create a saved database row followed by a failed file export.

### Service and results

From `tarkov_optimizer_cli.loadout_application`:

```python
LoadoutApplicationService.optimize(request, execution) -> LoadoutApplicationResult
LoadoutApplicationService.preset(request, execution) -> LoadoutApplicationResult
LoadoutApplicationService.reprice(request, execution) -> LoadoutApplicationResult
LoadoutApplicationService.substitute(request, execution) -> SubstituteApplicationResult
LoadoutApplicationService.sensitivity(request, execution) -> SensitivityApplicationResult
LoadoutApplicationService.head(request, execution) -> HeadApplicationResult
```

Supporting public types are `OperationBinding`, `LoadoutApplicationError` and `APPLICATION_RESULT_SCHEMA_VERSION`.

The frozen envelope contains `schemaVersion`, `command`, `status`, `networkRequested`, echoed request, complete computation context and `contextIdentity`, `elapsedMs`, partial/incomplete/proof diagnostics, persistence receipt, export receipts and one presentation-neutral domain payload. `to_dict()` returns a detached JSON-safe copy.

## Example binding and request

```python
selector = SnapshotSelector(
    "pve",
    SnapshotCapabilityProfile.OPTIMIZATION,
    profile_revision_id="profile-revision-id",
)
request = OptimizeRequest(
    selector,
    OptimizeSpec(
        "root-weapon-id",
        LoadoutConstraints(budget_max_rub=120_000),
    ),
    OutputOptions(
        save=SaveRequest("caller-idempotency-key"),
        exports=(ExportRequest(ExportFormat.JSON, "explicit-result.json"),),
    ),
)
result = service.optimize(request, ExecutionControl.start(120))
payload = result.to_dict()
```

The production composition root must provide one `OperationBinding` per `LoadoutCommand`. Only the sensitivity binding may set `supports_partial=True`.

## Verification evidence

All commands ran from `projects/cli/`. Because an independent worktree does not contain the ignored `.venv`, the commands used the baseline worktree's existing executables; `PYTHONPATH` pointed at this worktree's `src`. Ruff ran with `--no-cache`, while mypy/pytest cache and temporary outputs were redirected outside the worktree because of the managed sandbox.

```text
ruff check --no-cache src tests
PASS

ruff format --check --no-cache src tests
PASS: 95 files already formatted

python -m mypy --strict src tests
PASS: 95 source files

focused pytest (application/contracts/snapshot/execution)
164 passed in 0.30s
0 skipped / 0 xfailed

focused branch coverage over the five T11 modules
164 passed in 0.63s
97% combined branch-aware coverage

full configured pytest
934 passed in 24.11s
0 skipped / 0 xfailed
95.29% total branch-aware coverage (required 95%)

design-link, decision-register, readiness, golden-manifest and embedded-Markdown validators
PASS: 100 decisions and all 9 M3 golden fixtures independently verified

clean-room/dependency/credential boundary scan over all T11 source and tests
PASS: 0 legacy-reference, forbidden-dependency or credential-literal hits

git diff --check
PASS
```

The independent Windows worktree checks out tracked text using
`core.autocrlf=true`, while the golden manifest records repository LF bytes.
Therefore the golden validators were run against an LF-exact archive produced
from `HEAD` with `git -c core.autocrlf=false archive`; the checked-in fixtures
and manifest were not modified.

Critical fake-backed workflows covered: all six typed methods, exact call order, one frozen context object, one absolute deadline/token/sink, pre-solve validation failure, ordinary cancel/deadline with zero publication, valid sensitivity partial, revalidation-before-delivery, snapshot drift, cross-context rejection, atomic delivery failure, stable error mapping/redaction, immutable JSON-safe output and deterministic request normalization.

No browser verification was run because T11 and CLI v1 have no browser or WebUI surface. No security tool beyond existing configured gates was added; the explicit boundary scan and diff review found no secrets, network/UI imports, subprocess use or legacy dependency.

## Integration instructions

1. Integrate T11 after T10 and before T12/T13, following the normative Wave 1 order.
2. T12 should implement `LoadoutSolverPort`; it must not wrap the small exhaustive oracles as the production adapter and must not replace `SolverOutcome` with a competing status/proof envelope.
3. T13 should implement `ResultDeliveryPort` and may compose `ResultPersistencePort` plus `ResultExportPort`, but it must preserve all-or-none delivery semantics and return the exact receipt types above.
4. T20–T22 should build command-specific validators/model builders/canonicalizers/revalidators and reuse `OperationBinding`; they must not fork request or result envelopes.
5. The integration composition root must register exactly six bindings. `supports_partial=True` is accepted only for `LoadoutCommand.SENSITIVITY`.
6. Run focused tests after each Wave 1 merge, then the full configured suite. If T10 changes the concrete snapshot payload, preserve `SnapshotSelector`, `context_identity`, `freeze()` and `assert_current()` semantics.

## Deliberate elaborations and known limitations

- There is no semantic deviation from `shared-architecture.md`.
- The shared persistence/export step is refined into an atomic `ResultDeliveryPort`; the two lower-level protocols remain public adapter seams. This is an elaboration needed to make rollback/no-partial-publication testable.
- Timeout is carried by `ExecutionControl`, not duplicated inside each request. This preserves the shared service signature and guarantees one captured absolute deadline.
- Top-level `schemaVersion=1` is the application-envelope schema. The SQLite schema version remains inside the echoed `ComputationContext`.
- No concrete solver, reachable-model projector, Result adapter, CLI parser/renderer or SQL behavior is included. Those remain T12, T13 and Wave 2/T23 responsibilities.
- Real database/file atomic delivery and real Catalog performance remain integration acceptance work; this branch proves only the port contract and kernel behavior with independent fakes.
