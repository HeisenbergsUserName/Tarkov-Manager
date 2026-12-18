# T21 — M3 preset, reprice and substitute vertical slices

## Goal

Deliver `loadout preset`, `loadout reprice` and `loadout substitute` application slices using the official default preset, immutable stored results and full-tree revalidation. Shared CLI registration remains T23-owned.

## Base and dependencies

- Branch from `M3_CORE_BASE`.
- Consume T10 preset/taxonomy data, T11 application ports, T12 solver and T13 result lifecycle.
- Read all requirement 2, R8-FR-002/003/004, decisions L-03～L-07 and relevant M3 golden.

## Exclusive write scope

- new preset/reprice/substitute application service modules;
- task-owned command fragments/presenters;
- focused tests and handoff docs.

Do not edit `cli.py`, migrations, shared ports, solver/repository internals or global status docs.

## `loadout preset`

- only the current signed defaultPreset may be baseline;
- stable instance/path hydration, ammunition ignored as required, direct whole-preset acquisition reported separately;
- path/subtree locks, baseline validation, kept/removed/added/replaced/moved and work instructions;
- strict performance-first incremental objective;
- purchase, frozen recovery quote set, optional flea slots and net upgrade budget;
- optional save/export only after independent full revalidation.

## `loadout reprice`

- input is one immutable result ID or an explicit complete tree file, never both;
- result input preserves structure/mode/parent; tree input requires explicit context selectors;
- rebuild all routes, capacities, batches, recovery, budget and validity;
- ordinary invalid result cannot save; only explicit manual-tree `allowViolationSave` may create `valid=false` with violation codes/overage.

## `loadout substitute`

- immutable source result plus target path;
- enumerate/apply candidates by complete-tree simulation, not local stats only;
- return structural compatibility, selectable state, path changes and stable rejection diagnostics;
- applied candidate rebuilds attributes, procurement and validation and creates a child result.

## Tests

All preset/incremental/recovery/result-lifecycle golden cases; duplicate baseline instances; locks; missing quotes; negative advantage; stale result; cross-mode/profile; manual violation authorization; candidate causing remote tree conflict; rollback and parent immutability.

## Completion definition

Three services and fragments satisfy their contracts through public ports, all normal/failure/boundary paths pass, and no shared hot file is modified.

## Integration handoff

Provide argv/output examples, fragment API, commit SHAs, result-parent semantics, any approved manual-tree file schema and exact T23 wiring steps.
