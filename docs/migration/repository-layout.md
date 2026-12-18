# Repository and resource layout

## Final layout

```text
Tarkov/
├─ README.md                       workspace overview
├─ AGENTS.md                       clean-room rules
├─ docs/                           cross-version source of truth
│  ├─ architecture/
│  ├─ decisions/
│  ├─ requirements/
│  ├─ migration/                   records and archived legacy frontend assets
│  ├─ design/                      standalone Paper Dashboard reference
│  └─ development/
├─ projects/
│  └─ cli/                         clean-room CLI rewrite
└─ references/
   └─ external/                    RatScanner/Cultist research snapshots
```

## Historical move manifest

| Original path | New path | Ownership |
|---|---|---|
| `src/`, `tests/` | `projects/legacy/` | frozen legacy code/tests |
| `items/`, `config/`, `output/` | `projects/legacy/` | legacy resources and user/runtime data |
| `pyproject.toml`, `uv.lock` | `projects/legacy/` | legacy dependency environment |
| `start_webui.*` | `projects/legacy/` | legacy Windows launchers |
| `Readme.md`, `Prompt.md` | `projects/legacy/README.md`, `projects/legacy/Prompt.md` | legacy usage and maintenance memory |
| current implementation docs/generated reports | `projects/legacy/docs/` | legacy evidence |
| behavior contracts and detailed designs | `docs/requirements/` | clean-room specification inputs |
| target modular design and reports | `docs/architecture/`, `docs/decisions/` | target source of truth |
| `.review_sources/` | `references/external/` | ignored read-only external references |

## Pre-move inventory

- tracked legacy source files: 61;
- tracked legacy tests: 40;
- tracked item JSON files: 2,842;
- `items/`: approximately 58.7 MB;
- `config/`: approximately 103.7 MB including ignored snapshots;
- `output/`: approximately 106.5 MB and 638 runtime files;
- external review checkouts: approximately 37.7 MB and 450 files.

No resource was deleted during the split. Root `.venv` and tool caches are generated local state and are not part of either product contract.

## Post-move verification

- All 2,943 Git-tracked files formerly under `src/`, `tests/` and `items/` have the same Git blob hash at their new `projects/legacy/` path; mismatches: 0.
- From `projects/legacy/`, the frozen suite collected and passed all 434 tests after the move; total coverage remained 95.05%.
- `uv run mypy src` reported no issues across 56 source files, and `uv run ruff check .` passed.
- The two pytest warnings are the same Python 3.16 deprecation warning from OR-Tools-related boolean inversion; they are not move failures.
- No old runtime output, configuration snapshot or external reference checkout was deleted. Their eventual retirement remains a separate, explicit authorization step.

## Current runtime

- Run commands from `projects/cli/`, which owns its `pyproject.toml`, lockfile and virtual environment.
- Default CLI runtime data lives under `projects/cli/var/`.
- The retired legacy project's [frontend assets](archive/legacy-webui-frontend.zip) are retained as an archive. The standalone design template is kept under `docs/design/`.
