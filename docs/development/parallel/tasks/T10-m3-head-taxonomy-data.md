# T10 — M3 head taxonomy production data contract

## Goal

Replace the current fail-closed taxonomy placeholder with a formally published, versioned Catalog capability that `loadout head` can safely consume. This task does not implement CLI handlers.

## Base and dependencies

- Branch from `PARALLEL_BASE_M3`.
- Read R8-FR-005, decisions L-01/D-05/G-02, M3 plan and head golden.
- Preserve schema v13 preset/type behavior.

## Exclusive write scope

- `migrations.py` for the next schema version in Wave 1;
- `catalog_publisher.py` and its tests;
- `head_taxonomy_provider.py` and its tests;
- new taxonomy DTO/repository files if needed;
- a task-local handoff record.

Do not edit `cli.py`, solver modules, result modules, shared application modules or milestone status.

## Required contract

Publish signed facts for all required roles:

```text
helmet, attachment, eye_coverage, face_cover,
headset, headset_blocking, night_vision, thermal
```

The revision must include a taxonomy version, completeness flag, role→category rows and canonical content identity bound to the Catalog content hash. Old revisions migrate as incomplete. Missing roles, duplicate rows, unknown categories, unstable text, invalid booleans and hash mismatch fail closed.

Provider requirements:

- only relation tables, never category-name guessing or `raw_json` interpretation;
- bind `ComputationContext.catalog_revision` and context identity;
- optionally require active revision;
- reject stale, incomplete, schema-mismatched or tampered data;
- return frozen, deterministic `HeadTaxonomy` facts.

## Tests

- previous schema → new schema exactly once;
- old revision remains readable but taxonomy-incomplete;
- valid publish/load round trip;
- input/row order invariance;
- every missing/duplicate/orphan/unknown-role case;
- active/stale context and content tampering;
- Catalog publication atomicity and prior M2/M3 regression;
- focused evaluation with `loadout_head.py` against the approved golden.

## Completion definition

The production database can publish and load a complete taxonomy without test-created tables; incomplete evidence fails closed; full static/focused tests pass; migration/publisher review finds no P0/P1/P2.

## Integration handoff

Provide schema version, input JSON contract, DTO examples, commit SHAs, migration ordering, test evidence and any Catalog fixture update T20 must consume.
