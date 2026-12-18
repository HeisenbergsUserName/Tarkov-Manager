# T20 — M3 `loadout head` and `loadout optimize`

## Goal

Deliver two complete application-level vertical slices: deterministic head-equipment compatibility and from-zero weapon optimization. Produce command fragments and tests, but leave shared CLI registration to T23.

## Base and dependencies

- Branch from `M3_CORE_BASE` containing accepted T10～T13 integrations.
- Consume public taxonomy, application, solver and result ports; do not bypass them.
- Read R8-FR-001/005, decisions L-01/L-02/L-07/L-10 and M3 head/core golden.

## Exclusive write scope

- new `loadout_head_service.py` and `loadout_optimize_service.py`;
- task-owned request mapping/presenter/command fragment modules;
- focused tests and handoff docs.

Do not edit `cli.py`, migrations, shared ports, solver internals, repository internals or global status docs.

## `loadout head` behavior

- explicit helmet/root and mode/context selectors;
- published taxonomy only; no role guessing;
- recursive attachment chains, all simple paths, same-slot uniqueness, eye/face/headset conflicts;
- requested/resolved IDs and stable rejection reasons;
- read-only, no network, no profile requirement and no persistence unless the approved contract explicitly adds it;
- deterministic output under input permutation.

## `loadout optimize` behavior

- root weapon, mode, optional profile/profile revision, versioned constraints and solver time limit;
- frozen snapshot and production solver only;
- compatibility, conflicts, disabled, availability, capacities, attributes and budget as hard constraints;
- ordinary optimize cannot use sensitivity-only joint preset procurement;
- canonical tree, attributes, unique procurement ledger, proof state and independent full revalidation;
- optional explicit save/export through T13 ports;
- no implicit refresh/network.

## Tests

- head golden, cycles, truncation, same-slot double occupancy and taxonomy incomplete;
- from-zero golden, budget exact/minus-one, unavailable/missing route, cross-branch capacity and deterministic tie;
- snapshot/context drift, cancellation/deadline, solver non-optimal honesty, revalidation-before-save;
- human/JSON projections from one frozen result using command-fragment tests.

## Completion definition

Both services run end-to-end through public ports with production data fixtures, focused/static tests pass, and command fragments are ready for T23 registration. No shared hot file is modified.

## Integration handoff

Provide fragment registration API, example argv/output, commit SHAs, tests, performance observations and exact T23 wiring steps.
