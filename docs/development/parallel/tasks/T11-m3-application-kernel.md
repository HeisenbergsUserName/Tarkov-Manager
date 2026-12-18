# T11 — M3 Loadout application kernel

## Goal

Create the typed, solver-independent application boundary that all six Loadout commands use. It must coordinate frozen context, execution control and immutable results without implementing a production solver or CLI parser.

## Base and dependencies

- Branch from `PARALLEL_BASE_M3`.
- Use `shared-architecture.md` as the cross-branch interface contract.
- Read requirements 2, 3 and 8 plus decisions A-03/A-05/L-03/P-03/P-05/P-06.

## Exclusive write scope

- new application request/result/port modules;
- `loadout_snapshot.py` and `loadout_execution.py` where required;
- application-kernel tests and fakes;
- task-local interface/handoff documentation.

Do not edit `cli.py`, `migrations.py`, solver implementations, Catalog publisher, Result repository/export or milestone status.

## Required design

Define frozen typed requests for optimize, preset, reprice, substitute, sensitivity and head. Define:

- snapshot port;
- solver port references without concrete dependency;
- result persistence/export ports;
- progress sink and execution control;
- one JSON-safe, presentation-neutral application envelope;
- stable phase sequence and error mapping;
- explicit save/export options with no cross-process “current result”.

The kernel must make the correct operation order testable:

```text
validate → snapshot → model/solve → canonical result
→ independent revalidation → optional persistence/export
```

No partial result is allowed except operations whose contract says `supportsPartial`; ordinary cancel/deadline publishes nothing.

## Tests

Use independent fakes to prove call order, one frozen context, shared absolute deadline, cancellation, snapshot drift, validation failure before solve, revalidation before save, rollback/no publish on failure, and JSON-safe immutable output.

## Completion definition

All six use cases can be expressed through typed ports and exercised with fakes; no database/solver/CLI implementation leaks into the kernel; Ruff/format/mypy/focused tests pass.

## Integration handoff

Publish the exact public Python types and protocols, example requests/results, commit SHAs and any deliberate deviations from `shared-architecture.md`. T20～T22 must not invent competing envelopes.
