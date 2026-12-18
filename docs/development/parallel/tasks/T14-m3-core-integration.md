# T14 — M3 core integration checkpoint

## Goal

Integrate the four Wave 1 branches into one verified `M3_CORE_BASE` without adding user-facing Loadout commands. Resolve only shared-contract mismatches needed by T20～T22.

## Base and dependencies

- Start from the exact `PARALLEL_BASE_M3` recorded by T00.
- T10, T11, T12 and T13 must each be `ready-for-integration` with commit SHAs and evidence.
- Create `codex/t14-m3-core-integration`; never integrate directly on `main`.

## Required work

1. Review every feature diff against its task ownership and requirements.
2. Merge/cherry-pick T10, T11, T12 and T13 in the order defined by the ownership matrix.
3. Preserve T11's application semantics; adapt concrete solver/result implementations rather than creating competing envelopes.
4. Resolve migration/dependency/lock conflicts explicitly and document the chosen versions.
5. Run all M1～M3-core regression, schema upgrade, Catalog publication, solver differential, result persistence and clean-room checks.
6. Request a focused independent review of the integrated core; fix P0/P1/P2.
7. Create an annotated `m3-core-base-*` tag and record the full commit ID.

## Exclusive write scope

T14 may edit Wave 1 shared integration points, dependency files and integration tests. It must not implement `loadout` CLI handlers, user-flow services owned by T20～T22, or mark M3 Complete.

## Validation

- Ruff check/format and full mypy source+tests;
- full pytest with coverage at least 95%;
- all design/M3 golden validators;
- schema upgrades through the integrated head version;
- small-graph differential solver checks;
- result save/open/export integration checks;
- no legacy dependency, implicit network, GUI/HTTP code or cross-module writer.

## Completion definition

One green, independently reviewed commit/tag contains the compatible T10～T13 contracts and is usable as the exact branch point for T20/T21/T22. M3 remains In progress.

## Handoff

Record integrated commits, conflict resolutions, schema/dependency versions, full test evidence, public interfaces and the exact tag/SHA named `M3_CORE_BASE`.
