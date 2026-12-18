# M4 Market Intelligence acceptance draft

- Date: 2026-10-05
- Work package: T30 / M4 Market Intelligence
- Branch: `codex/t30-m4-market`
- Base: `M3_ACCEPTED_BASE` (`9d9b3169e53bcaf0280c7480be25939b26ff9478`)
- Implementation commit: `713f044`
- Status: **READY FOR T40 INTEGRATION; NOT M4 COMPLETE**

This draft records the module-owned evidence delivered by T30. T40 remains responsible for the shared migration number, CLI composition-root wiring, shared result-query routing, integrated test run, shared status/parity updates, and the final M4 acceptance decision.

## Delivered scope

- `market radar` supports snapshot, history, and acquisition bases; typed name/category, availability, price/depth/confidence/profit, flea-state, and direction filters; deterministic tie-breaking; and no implicit refresh.
- `market compare` always returns the fixed `PVE`, `PVP`, `PVPS` column set. Each cell independently reports value, source identity, confidence, or a typed missing/failure reason. Optional Loadout structure reuse is read-only and resolves player/theoretical values independently per mode.
- `market price-gap` has two explicit views:
  - `quote_resale`: evaluates cash/barter trader quotes by batch, unlock and buy-limit constraints, then exposes flea and trader exits with fee-before-quantity rounding.
  - `flea_to_trader`: starts from the selected flea price and compares trader exits without substituting the recursive acquisition minimum.
- The read side reuses published Catalog/Economy DTOs and the Loadout result-query service. It does not infer business fields from `raw_json`, cross-fill modes, perform network actions, or convert missing values to zero.
- Result identities are deterministic and immutable. Save/export remains explicit, no-overwrite, UTF-8, and transactionally rolls database writes back when delivery fails.
- `MARKET_SCHEMA_SQL` is an unnumbered module fragment for T40. T30 did not change the central migration registry or schema head (`v16`).
- `market_command.py` is an isolated parser/dispatch/render fragment. T30 did not modify the shared `cli.py` or command registry.

## Requirements 4 and 9 negative evidence

Focused tests cover the following fail-closed cases:

- one, two, or all comparison modes fail; failed and absent records remain distinguishable and never borrow another mode's value;
- PVPS partial evidence remains partial, while mode-unique records use `record_missing` and null values;
- comparison history uses aligned UTC windows and exposes source skew; stale, future-dated, outlier-heavy, shallow, and missing-offer-count evidence lowers or removes confidence instead of inventing data;
- radar acquisition values preserve their stated basis and published generation identity;
- Loadout inputs must be verified, immutable result structures; player/theoretical and unknown components resolve independently and remain null when unavailable;
- price-gap handles cash and barter quotes, per-batch rounding, missing inputs, unlocks, buy limits, `noFlea`, both exits, and selected-flea-to-trader semantics;
- filter boundaries, equal-value sorting, frozen identities, mode isolation, immutable persistence, explicit no-overwrite export, seal verification, and atomic rollback are exercised;
- malformed public requests fail before repository, Loadout, or output ports are called.

No source-skew pass/fail threshold is fabricated: until the shared decision is calibrated, the result carries the measured skew with `not_calibrated`/null threshold semantics. The published Economy acquisition graph already guarantees unique route identities; Market preserves the canonical route/evidence identifiers it receives rather than rebuilding or deduplicating the graph.

## Verification evidence

Run from `projects/cli` unless noted otherwise:

- Ruff lint: `All checks passed!`
- Ruff formatting: `147 files already formatted`
- mypy: `Success: no issues found in 147 source files`
- focused Market suite: `105 passed, 1330 deselected in 73.42s`
- full CLI suite: `1435 passed in 1457.53s (0:24:17)`
- full-suite coverage: `95.29%` (required minimum `95%`)
- performance case: 5,001 radar items completed in `0.25s`, below the independently asserted local `5s` budget
- documentation/golden validation on an LF-normalized disposable copy: `PASS: links, 100 decisions, readiness, golden hashes, embedded Markdown`
- independent M3 golden recomputation: `PASS: 9 M3 golden fixtures and manifest hashes independently recomputed`
- staged diff check: clean

The LF-normalized copy is necessary only because the documented Windows checkout behavior rewrites tracked golden JSON to CRLF; the disposable copy changes no repository file. Browser verification is not applicable: M4 is CLI-only and the repository rules prohibit adding browser or GUI surfaces in this phase.

## Integration boundary and remaining acceptance work

T40 must integrate the unnumbered schema fragment and command fragment without changing the business formulas or missing-value rules, then run the full integrated static, migration, focused, golden, and full-suite gates. Only after that run may T40 update the shared implementation status/parity documents and decide whether to mark M4 complete.
