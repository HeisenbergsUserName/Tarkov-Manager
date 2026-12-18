# T22 — M3 sensitivity vertical slice

## Goal

Deliver full and incremental budget/weight sensitivity as a foreground, cancellable application flow with honest proof/partial semantics. Shared CLI registration remains T23-owned.

## Base and dependencies

- Branch from `M3_CORE_BASE`.
- Consume T11 application/execution, T12 production point solver and T13 immutable result ports.
- Use the approved preset/procurement contracts without editing T21 files.
- Read all requirement 3, decisions L-08/L-09/P-03/P-05 and all sensitivity/joint-preset golden fixtures.

## Exclusive write scope

- new sensitivity application service and command fragment;
- existing sensitivity domain/runner only for defects exposed by the vertical slice;
- focused tests and handoff docs.

Do not edit `cli.py`, migrations, shared ports, solver adapter, repositories or global status docs.

## Required behavior

- `full|incremental` build modes with explicit context;
- default seven budget points and validated custom axes;
- fixed 101-point logarithmic recoil-weight domain;
- solution identity dedup without deleting point rows;
- sensitivity-only official preset joint procurement with one unique batch ledger;
- one absolute deadline covering preparation, all solves, validation and packaging;
- only independently revalidated points enter output;
- only OPTIMAL + complete proof points establish exact boundaries;
- timeout/cancel may return partial only when at least one approved point exists, with reasons and unproven boundaries;
- explicit `savePartial` and selected-solution save; no implicit persistence.

## Tests

Budget/weight/joint-preset golden; full/incremental separation; duplicate structures; INFEASIBLE/FEASIBLE/UNKNOWN; deadline before/during solve; cancellation; candidate truncation; no valid point; partial save authorization; stable order/identity; parent/result publication rollback.

## Completion definition

The service produces contract-complete results through public ports, preserves proof honesty under every terminal state, passes golden/static/focused tests and provides a command fragment ready for T23.

## Integration handoff

Provide argv/output examples, phase events, partial/exit mapping, commit SHAs, test results and exact T23 registration instructions.
