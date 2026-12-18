# M6 Item Scanner acceptance draft

Status: T32 feature branch candidate; final milestone registration and acceptance belong to T40.

## Scope and privacy

- `scan image FILE` reads one explicit regular local file and supports bounded 8-bit, non-interlaced PNG plus P2/P5 PGM.
- Recognition is English OCR-first using the independently authored, offline `ocr-name-bitmap-v1` resource. No RatScanner code, model, data, icon cache or asset is present.
- No screenshot API, screen coordinate, process hook, global hotkey, resident process, HTTP server, overlay, mouse/keyboard input or implicit network action exists.
- Input bytes, image pixels, paths and basenames are never stored. A successful scan stores only hashes, dimensions, format, timing, candidate IDs/scores and stable error codes.
- Diagnostic export is JSON-only, atomic, no-overwrite, and always image/path/basename free. There is deliberately no ROI flag in M6.

## Recognition and corrections

- Candidate identity uses only stable item IDs and the English/`und` Catalog name/alias set; requested presentation locale cannot change ordering or status.
- `accepted` requires the resource-bound signed threshold profile and a unique score/margin pass. Unsigned profiles fail closed to `ambiguous`, matching `GOLDEN-R5-SAFE-001`.
- Missing Economy data produces explicit unavailable enrichment without changing recognition scores or status.
- Corrections are soft-removable, limited to one exact `(image hash, resource version, feature hash)` scope, limited to five original candidates, and cannot select an item outside those candidates or the named Catalog revision.

## Declared capability limit

The built-in provider is a compact 5x7 bitmap-name OCR baseline intended for independently generated text fixtures and similarly rendered high-contrast labels. It is not a general game-screenshot OCR model, does not claim Chinese OCR, icon recognition, rotation-invariant icons, weapon-assembly recognition, durability, or remaining-use recognition. Expanding that capability requires a separately reviewed resource/provider and dependency gate.

## Acceptance matrix

| Requirement | T32 evidence |
|---|---|
| explicit local file, bounded decode | PNG/PGM normal, corrupt, unsupported, symlink and oversized tests pass |
| accepted/ambiguous/not_found | signed-resource golden plus unsigned safe-threshold regression pass |
| blur/contrast/skew handling | independent blurred, low-contrast and row-shifted raster cases pass |
| deterministic, locale-neutral candidates | shuffled Catalog and `en`/`zh-CN` presentation tests pass |
| local reversible correction | add/list/apply/remove and resource/feature mismatch tests pass |
| privacy | schema/static/no-persistence, immutable rows and redacted export tests pass |
| local performance | synthetic 2560x1440 PGM decode plus OCR: 0.41 seconds, below the 5-second uninstrumented ceiling |
| static boundaries | Ruff, format, strict mypy and clean-room/forbidden-capability scans pass |
