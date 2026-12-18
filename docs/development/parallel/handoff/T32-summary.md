# T32 M6 Scanner handoff

This record is completed after implementation verification. T40 must independently review the listed commits and evidence rather than treating this summary as acceptance.

## Git identity

- base: `M3_ACCEPTED_BASE^{}` / `9d9b3169e53bcaf0280c7480be25939b26ff9478`
- branch: `codex/t32-m6-scanner`
- worktree: `.\_worktrees\t32-m6-scanner`
- implementation commit: `7b1d89a64ddd95d1599b448efccec6383a81302c`
- tests/evidence commit: `0be420eb3326617c55df5fff77145b322c10a7b7`
- cross-platform resource-integrity fix: `8bac02c94feb365bcf4c52f731bc7025979cf48c`

## Delivered boundary

- New code is confined to `scanner_*` modules plus the independent `scanner_resources` package. Tests and documentation are likewise Scanner-specific.
- `scan image FILE` reads one explicit regular local file. The bounded standard-library decoder supports 8-bit, non-interlaced PNG and P2/P5 PGM; it rejects symlinks, corrupt/unsupported input, files over 8 MiB, dimensions over 4096 x 4096, and more than 4,194,304 pixels.
- The offline `ocr-name-bitmap-v1` provider supplies deterministic English bitmap-name OCR, stable candidate ordering and signed thresholds for `accepted`, `ambiguous`, and `not_found`.
- Candidate identity comes only from stable item IDs and `en`/`und` Catalog names/aliases. Locale is presentation-only. Economy is read in one snapshot and is optional enrichment; missing data is explicit and cannot change recognition.
- Corrections are local, soft-removable, limited to five original candidates, and exact-scoped by image SHA-256, resource version and feature SHA-256.
- Successful scans persist only redacted metadata. There are no image bytes/pixels, paths or basenames in the schema or export. Diagnostic rows are immutable; JSON export is atomic and no-overwrite.
- No screenshot capture, global hotkey, overlay, resident process, HTTP endpoint, implicit network action, ROI option, mouse input or keyboard simulation was added.
- No dependency or lock-file change was made, and no dependency/model/resource download was needed.

## T40 registration instructions

1. Merge T32 only after reviewing its diff against the accepted M3 base.
2. Assign the next conflict-free global migration version to `scanner_schema.SCANNER_SCHEMA_SQL`, then seed exactly one active bundled row with `install_scanner_schema`'s field values. Do not call the test helper from a migration transaction after `executescript`; translate the DDL and parameterized seed into the central migration convention. Preserve foreign-key ordering after the Catalog tables exist.
3. Run migration tests from every T40-supported starting version, repeat initialization, forced next-migration rollback, backup/restore, the diagnostic immutability triggers, and the partial unique indexes.
4. In `cli.py`, import `register_scan_commands`, `create_scanner_runtime`, `dispatch_scan_command`, and `render_scan_result`; call `register_scan_commands(root_subparsers)` once. For `args.command == "scan"`, construct `create_scanner_runtime(database)`, dispatch with `dispatch_scan_command`, and render through `render_scan_result(payload, args.output)`. Do not load Scanner resources or create its runtime for unrelated commands.
5. Preserve exit mapping through existing `AppError`: validation `2`, unavailable schema/resource/Catalog `3`, unexpected internal failure `10`.
6. Build and inspect the distributable wheel to confirm both JSON files under `scanner_resources` are packaged, then rerun the resource integrity and CLI smoke tests from that installed wheel.
7. Do not add ROI/image diagnostic options, capture, hotkeys, overlays, icon-provider advertising, background services or implicit refresh during integration.

## Delivered and verified

- Scanner tests: `30 passed in 48.35s` with `--no-cov`.
- Full CLI suite: `1361 passed in 1193.70s`; total branch-aware coverage `95.13%`.
- Scanner module coverage: 842 statements, 256 branches, aggregate `95%`; individual modules range from `89%` to `100%`.
- Uninstrumented local performance: the 2560 x 1440 PGM decode plus OCR test completed its call in `0.41s`, below the published five-second ceiling.
- Static checks: `ruff check .` passed; `ruff format --check .` reported 150 files formatted; strict mypy passed across 85 source files.
- Privacy/golden cases cover clear accept, close-name ambiguity, unknown text, unsigned-threshold fail-closed, corrupt/unsupported/oversized files, blur, low contrast, row skew, locale invariance, missing Economy, correction lifecycle, resource tamper, immutable redacted diagnostics and forbidden-capability source scans.
- The new golden is intentionally under `docs/development/evidence/scanner/`; T32 did not edit the shared global golden manifest.

## Inherited validation issue

The untouched accepted base `9d9b3169e53bcaf0280c7480be25939b26ff9478` fails both `validate_design_artifacts.py` and `validate_m3_golden.py` when `docs/` is extracted directly with `git archive`: committed global golden bytes do not match multiple SHA-256 values in `docs/development/golden/manifest.json` (including `m3-loadout-core-small-graph.json` and `scanner-safe-threshold.json`). This predates T32, reproduces without T32 files, and must not be repaired by silently rewriting shared fixtures on this branch. T40 should reconcile that manifest separately before using either validator as a release gate.

## Declared limitation

This is a compact, independently authored 5x7 bitmap-name OCR baseline for synthetic and similarly rendered English labels. It is not a general game-screenshot OCR model and does not claim Chinese OCR, icon recognition, arbitrary rotation, weapon-assembly recognition, durability or remaining-use recognition. Expanding provider capability requires a separately reviewed resource/dependency gate.
