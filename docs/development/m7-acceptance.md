# M7 CLI v1 acceptance

- Date: 2026-10-11
- Branch: `codex/t40-m7-release`
- Base: `M3_ACCEPTED_BASE` (`9d9b3169e53bcaf0280c7480be25939b26ff9478`)
- Package: `tarkov-optimizer-cli` 1.0.0
- Database head: schema v20
- Status: **Complete — local MVP validated; release commit/tag not created**

The final full-suite coverage gate and the independent P0/P1/P2 review have passed. The locally built CLI v1 package is an accepted MVP candidate. Creating a release commit, tag or remote publication remains a separate explicitly authorized action.

## Integrated work packages

| Work package | Reviewed source commits | T40 cherry-picks | Integration disposition |
|---|---|---|---|
| T30 / M4 Market | `713f044`, `a48b1f4` | `590eede`, `11f155e` | Accepted; central schema v17, root command and shared Result routing added |
| T31 / M5 Ritual | `d96fcf7`, `ff56665` | `2d13673`, `53d46cc` | Accepted; central schema v18 and root command added |
| T32 / M6 Scanner | `7b1d89a`, `0be420e`, `8bac02c`, `f089d6e` | `6c754cf`, `2c5537f`, `d793df9`, `96d5fa7` | Accepted; central schema v19 and root command added |
| T40 integration | current branch | pending release commit | schema v20 adds immutable Ritual recipe-removal tombstones required by R6-FR-003 |

There were no semantic cherry-pick conflicts. T40 corrected two Windows CRLF-sensitive Scanner test assertions, made golden validators hash Git text with CRLF normalized to LF, and narrowed test-only type annotations. None of those changes alter a domain formula or missing-value rule.

Each source worktree was clean and based directly on `M3_ACCEPTED_BASE`; metadata review found no changes under `projects/legacy` or T40-owned shared hot files. Before integration, fresh focused runs were T30 104 passed, T31 104 passed and T32 30 passed (the first T32 attempt hit only a stale pytest temp-directory permission error and passed when redirected to a new isolated base). After each ordered cherry-pick, the corresponding focused suite was rerun before proceeding.

## Requirements 1-9 traceability

| Requirement | Current evidence |
|---|---|
| 1 — recursive cost/profit graph | [`m2-acceptance.md`](m2-acceptance.md); [`test_acquisition_pricing.py`](../../projects/core/tests/test_acquisition_pricing.py), [`test_economy.py`](../../projects/core/tests/test_economy.py), [`test_economy_sell.py`](../../projects/core/tests/test_economy_sell.py) |
| 2 — preset incremental build | [`m3-acceptance.md`](m3-acceptance.md); [`test_loadout_preset_service.py`](../../projects/core/tests/test_loadout_preset_service.py), [`test_loadout_lifecycle.py`](../../projects/core/tests/test_loadout_lifecycle.py) |
| 3 — multi-objective sensitivity | [`m3-acceptance.md`](m3-acceptance.md); [`test_loadout_sensitivity_service.py`](../../projects/core/tests/test_loadout_sensitivity_service.py), [`test_loadout_sensitivity_runner.py`](../../projects/core/tests/test_loadout_sensitivity_runner.py) |
| 4 — fixed three-mode Market comparison | [`test_market_golden.py`](../../projects/core/tests/test_market_golden.py), [`test_market_service.py`](../../projects/core/tests/test_market_service.py), [`m4-acceptance.md`](m4-acceptance.md) |
| 5 — local item Scanner CLI | [Historical acceptance](m6-acceptance.md). [Removed from the current version](desktop-workbench-2026-12-14.md). |
| 6 — Ritual planner CLI | [Historical acceptance](m5-acceptance.md). [Removed from the current version](desktop-workbench-2026-12-14.md). |
| 7 — CLI platform/data | [`m1-acceptance.md`](m1-acceptance.md); [`test_database.py`](../../projects/core/tests/test_database.py), [`test_database_migrations.py`](../../projects/core/tests/test_database_migrations.py); installed-wheel commands recorded below |
| 8 — Loadout core/head | [`m3-acceptance.md`](m3-acceptance.md); [`test_loadout_t20_head_optimize.py`](../../projects/core/tests/test_loadout_t20_head_optimize.py), [`test_loadout_substitute_service.py`](../../projects/core/tests/test_loadout_substitute_service.py) |
| 9 — Market radar/price-gap | [`test_market_service.py`](../../projects/core/tests/test_market_service.py), [`test_market_statistics.py`](../../projects/core/tests/test_market_statistics.py), [`test_market_performance.py`](../../projects/core/tests/test_market_performance.py), [`m4-acceptance.md`](m4-acceptance.md) |

The detailed parity-to-test mapping is maintained in [`legacy-feature-parity.md`](../migration/legacy-feature-parity.md). Browser/WebUI, HTTP jobs, live capture, global hotkeys, overlays and resident processes are approved product-form changes or Future desktop scope, not hidden CLI v1 omissions.

## Database and integration evidence

Run from `projects/cli` unless stated otherwise.

| Gate | Command | Result |
|---|---|---|
| Central migration lifecycle | `uv run pytest --no-cov -q tests/test_database.py tests/test_database_migrations.py --basetemp .test-runs/migrations-v20` | 71 passed; fresh install plus every supported v1-v19 upgrade to v20, rollback, lock, backup/restore and corruption cases |
| Root M4-M6 integration | `uv run pytest --no-cov -q tests/test_m7_integration.py --basetemp .test-runs/m7-v20` | 23 passed |
| Shared CLI/Result regression | focused CLI, M3 integration and Result suite | 126 passed |
| Combined M4-M6 modules | Market, Ritual and Scanner focused suites | 238 passed |
| Ritual R6 completion | Ritual command/persistence/solver suites | 104 passed |
| Static privacy/clean-room | `uv run pytest --no-cov -q tests/test_clean_room.py tests/test_scanner_static_privacy.py` | 5 passed |
| Ruff | `uv run ruff check .` | PASS |
| Format | `uv run ruff format --check .` | PASS |
| Strict mypy | `uv run mypy --no-incremental src tests` | PASS, 177 source files |
| Design validator | `uv run --project projects/cli python docs/development/validate_design_artifacts.py` | PASS: links, 100 decisions, readiness, golden hashes and embedded Markdown |
| Independent M3 golden oracle | `uv run --project projects/cli python docs/development/validate_m3_golden.py` | PASS: 9 fixtures recomputed |
| M4-M6 local performance | dedicated Market 5,001-item, Ritual 200-candidate and Scanner 2560x1440 tests with `--no-cov` | 3 passed under their five-second ceilings |
| Full branch coverage | `.\.venv\Scripts\python.exe -m pytest --basetemp .test-runs\full-mvp-20261011` | PASS: 1616 passed, 0 skipped/xfail, branch-aware coverage 95.13% (required 95%) |
| Independent minimal-context review | P0/P1/P2 review, repair and repeat review | PASS: 0 unresolved P0/P1/P2; cancellation atomicity regression added, R6/R7 save/export contract reconciled and stale package evidence replaced |

## Package and installed entry point

- The frozen dependency/license/offline-asset inventory is [`cli-v1-dependencies.md`](cli-v1-dependencies.md).
- `uv lock --check`: PASS; `uv sync --frozen`: PASS.
- `uv build --wheel --out-dir .test-runs/dist-mvp-20261011`: built `tarkov_optimizer_cli-1.0.0-py3-none-any.whl`.
- Wheel SHA-256: `6f3d56ca1929a59cfaa754e6250e5306553383de3bbf72e9ed9f341e6281ee40`.
- Wheel inspection: console entry point plus `ritual_assets/reviewed_rules_v1.json` and `scanner_resources/ocr-name-bitmap-v1.json` present.
- Clean offline local install: `uv pip install --offline` installed only `tarkov-optimizer-cli==1.0.0`.
- Installed `tarkov --format json about`: version 1.0.0, schema v20, `networkOnStartup=false`.
- Installed entry point initialized and inspected a disposable v20 database, listed Ritual recipes and rendered Market/Ritual/Scanner help successfully.

The first sandboxed launcher attempt could not start uv's Python outside the workspace. The same installed executables passed when the environment allowed that interpreter to launch; this was a sandbox execution boundary, not an application or wheel defect.

## Legacy retirement boundary

The metadata-only [`legacy-retirement-assessment.md`](../migration/legacy-retirement-assessment.md) records the exact Git tree, file/byte counts, dependency boundary and keep/archive/delete recommendation. T40 read no legacy source and moved or deleted nothing; the current delete set is empty.

## Release decision

M4, M5 and M6 have integrated feature evidence. M7 is **Complete** and CLI v1 is a locally validated MVP candidate: all required technical gates pass and the repeat review has no unresolved P0/P1/P2 findings. No release commit, tag or remote publication was created because that external release action was not authorized.
