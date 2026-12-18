# T00 — Git baseline and current gate restoration

## Goal

Turn the existing split workspace into a reproducible Git baseline that future worktrees can actually inherit. Do not add new product behavior.

## Prerequisites

- User has authorized this work package and Git commits.
- Read `AGENTS.md`, the global handoff, parallel README, shared architecture and Git workflow.
- Confirm current branch/HEAD and inspect the complete dirty tree before staging.

## Current evidence

- Old tracked `HEAD`: `04b3a494373f` on `main`.
- `docs/`, `projects/cli/`, `projects/legacy/` and `AGENTS.md` are untracked.
- Root files formerly belonging to legacy appear deleted because they were moved.
- Current runtime: 802 tests pass, branch-aware coverage 95.09%.
- Ruff lint and source-only mypy pass.
- Ruff format fails only in `head_taxonomy_provider.py`.
- Full mypy has seven test errors recorded in the global handoff.
- Design validator and nine M3 golden fixtures pass.

## Required work

1. Verify the move against `docs/migration/repository-layout.md` and `docs/development/m0-acceptance.md`.
2. Confirm ignored runtime/user data are not staged: `.venv`, caches, `projects/cli/var`, legacy output, external checkouts and audit temp directories.
3. Format `head_taxonomy_provider.py` without semantic edits.
4. Fix the seven mypy test typing issues without weakening strict settings or adding broad ignores.
5. Re-run all static/test/design gates.
6. Update factual drift in CLI README, M3 progress, implementation status and database ownership, while keeping M3 `In progress` and explicitly marking unfinished audits.
7. Stage only reviewed paths. Preserve all user changes and verified moves; do not use blanket cleanup/reset.
8. Create a baseline commit and annotated tag; record full commit SHA and tag in a handoff note.

## Exclusive files

T00 may touch any file only to restore the current baseline and documentation accuracy. No other Agent runs concurrently. It must not implement a new feature.

## Validation

From `projects/cli/`:

```text
ruff check src tests
ruff format --check src tests
mypy --no-incremental --strict src tests
pytest -q with a fresh basetemp and coverage >=95%
```

From root:

```text
validate_design_artifacts.py
validate_m3_golden.py
git diff --check
clean-room/path/import searches
```

Run `uv lock --check` only if an existing uv executable is available. Do not install from the network without approval; record the missing tool if unavailable.

## Completion definition

- All available gates are green.
- The complete split/new CLI state is tracked in one reviewed baseline commit.
- No runtime/user/cached artifact is tracked.
- A tag such as `parallel-base-m3-YYYYMMDD` resolves to the recorded commit.
- A new worktree from that tag contains all current docs, legacy frozen project and clean-room CLI.

## Handoff

Record commit, tag, exact staging scope, test results, any unavailable tool and the exact command future Agents should use to create worktrees.
