# T23 — M3 integration, CLI and acceptance

## Goal

Integrate T10～T22 into the public CLI, resolve cross-branch contracts, run real local performance/acceptance and mark M3 complete only if every M3 requirement and parity obligation is proven.

## Base and dependencies

- Start from `M3_CORE_BASE` on `codex/t23-m3-integration`.
- Merge/cherry-pick reviewed T20, T21 and T22 commits; inspect every diff.
- No feature branch summary is accepted without re-running its evidence.

## Exclusive write scope

- `cli.py` and shared command registration;
- final migration registration/conflict resolution;
- CLI integration/E2E/performance tests;
- `projects/cli/README.md`;
- M3 progress, implementation status, database ownership and parity matrix;
- new `m3-acceptance.md` only if complete.

## Integration requirements

- register all six Loadout commands with strict argparse schemas;
- keep global output format separate from artifact format;
- stdout final result, stderr progress/errors, stable exit codes;
- no implicit network or startup write;
- all commands use one frozen application result for human/JSON/export;
- Ctrl+C/deadline transaction behavior and partial semantics match contracts;
- result list/show/export and producing-command save operate end-to-end;
- no cross-mode/profile/context fallback;
- migrations upgrade from every supported prior schema and remain restore-safe.

## Acceptance work

1. Reconcile all M3 golden and requirement 2/3/8 acceptance matrices.
2. Convert M3 parity placeholders into actual test names.
3. Run real published Catalog local benchmarks for optimize, preset, head and sensitivity.
4. Run concurrency, cancellation, rollback, immutable result and export tests.
5. Run full Ruff/format/mypy/pytest coverage>=95%, design/golden validators, lock check when available and clean-room searches.
6. Request an independent read-only review with only necessary M3 context; fix all P0/P1/P2.

## Completion definition

M3 is Complete only when all six CLI flows, persistence/export, proof semantics, performance, migration, parity and independent review have current reproducible evidence. Otherwise update progress honestly and leave M3 In progress.

## Git output

Produce a reviewed integration commit/tag such as `m3-accepted-YYYYMMDD`, record every included feature commit and publish `M3_ACCEPTED_BASE` for T30～T32. Do not push or open PR without user authorization.
