# T13 — M3 result lifecycle, presentation and export

## Goal

Finish the persistence/presentation boundary so all Loadout flows can save, reopen, derive and export one immutable canonical result without recomputation or index/domain drift.

## Base and dependencies

- Branch from `PARALLEL_BASE_M3`.
- Follow the envelope and ports in `shared-architecture.md`; keep adapters easy to bind to T11.
- Read decisions A-04/L-03/P-04/P-08/P-11 and R7-FR-006/R8-FR-003/004.

## Exclusive write scope

- `result_repository.py`, `result_service.py`, `result_export.py`;
- `loadout_repository.py`, `loadout_lifecycle.py`;
- new stored-result hydrator, persistence mapper and presenter modules;
- corresponding tests and task handoff.

Do not edit `cli.py`, migrations, Catalog publisher, solver/application modules or milestone status. If a schema change seems required, submit a precise migration proposal for T23 instead of editing `migrations.py`.

## Required capabilities

- public canonical identity used by both lifecycle policy and repository;
- transactional domain result + platform index publication;
- complete stored-result hydration into a frozen application result;
- parent/context/schema/mode/profile/plan validation;
- list/show routing for Loadout and sensitivity with fail-closed unknown modules;
- same-source human/JSON/Markdown presentation;
- atomic no-overwrite export with receipt hash/size;
- explicit initial/derived/invalid-manual save policies;
- old results remain readable and immutable; reprice/substitute create children.

Do not invent a process-global current result. `result save` must consume a complete explicit application result or be integrated into the producing command.

## Tests

Normal save/open/export, idempotent identity, duplicate conflict, rollback injection, tampered index/domain/seal, parent mismatch, mode/profile mismatch, stale context, target exists, suffix mismatch, concurrent publication and output determinism.

## Completion definition

An application fake can publish, reopen, derive and export a complete result through public ports; all consistency/tamper cases fail closed; focused/static tests pass.

## Integration handoff

Provide public adapter API, result schema examples, commit SHAs, any migration proposal and instructions for T20～T23 to request save/export without bypassing the facade.
