# Clean-room implementation policy

## Allowed

- Read requirements, selected decisions, public API documentation and generated parity manifests.
- Execute the frozen legacy CLI as a black box and compare normalized outputs.
- Create new hand-calculated fixtures and independently named types.
- Import legacy user data through a documented file-format adapter.

## Not allowed

- Copying or adapting functions, classes, tests, comments or internal schemas from `projects/legacy/src` or `projects/legacy/tests`.
- Adding the legacy source directory to `PYTHONPATH`, packaging dependencies or test fixtures.
- Treating legacy behavior that is absent from requirements as automatically correct.
- Porting WebState, HTTP routes or browser state into the CLI application layer.

## Required evidence per feature

1. Requirement IDs and selected decision IDs.
2. Independently written input/output contract.
3. Normal, missing, invalid, boundary and repeat-call cases.
4. A hand-derived or approved golden expected result.
5. Static dependency check proving no legacy import.
6. CLI acceptance command and captured exit code.
