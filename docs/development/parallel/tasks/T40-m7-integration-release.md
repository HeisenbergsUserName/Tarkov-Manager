# T40 — M7 integration, packaging and legacy retirement assessment

## Goal

Integrate accepted M4/M5/M6 branches with the M3 CLI, close every requirement/parity row, validate installation on the supported machine and produce a reversible release/retirement assessment. Do not delete legacy data.

## Base and dependencies

- Start from `M3_ACCEPTED_BASE` on `codex/t40-m7-release`.
- Merge/cherry-pick reviewed T30/T31/T32 commits and re-run all evidence.
- M3 must already be accepted; feature-branch acceptance drafts are not final evidence.

## Exclusive write scope

- shared CLI registration and help;
- central migration ordering/version and upgrade tests;
- dependency/lock reconciliation and packaging metadata;
- root/CLI README, implementation status, parity matrix and final acceptance docs;
- installer/package tests and retirement report.

## Integration work

1. Register Market, Ritual and Scanner command fragments without implicit startup work/network.
2. Merge module migration fragments into a monotonic, repeatable schema with backup/restore coverage from supported versions.
3. Reconcile Result routing/export for all modules.
4. Resolve dependencies and lock deterministically; document licenses and offline/runtime assets.
5. Validate human/JSON/error/exit behavior across all commands.
6. Verify module ownership: no cross-domain writer or copied formula.

## M7 acceptance

- every requirement 1～9 acceptance row has a real test/evidence link;
- every legacy parity row is implemented, approved product-form change or explicit future deferral;
- full Ruff/format/mypy/pytest coverage>=95%, all golden/design validators and clean-room scans pass;
- database fresh install, all supported upgrades, concurrent lock, backup/restore and corruption cases pass;
- installed CLI entry point works from a clean local environment;
- supported-machine performance and privacy gates pass;
- independent minimal-context review reports no P0/P1/P2.

## Legacy retirement boundary

Produce only an exact inventory, dependency report and recommended keep/archive/delete list. Do not move or delete `projects/legacy`, user config, resources or output without a separate explicit authorization after the user reviews the report.

## Completion definition

CLI v1 is installable and all M0～M7 contracts have current reproducible evidence; `implementation-status.md` and final acceptance correctly say Complete; a release commit/tag is recorded. If any module or gate is missing, leave M7 In progress and document the precise blocker.

## Git output

Record all integrated commits, conflict resolutions, schema versions, package artifact hashes and test commands. Do not push, publish a release or open a PR without user authorization.
