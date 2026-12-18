# T30 handoff: M4 Market Intelligence

## Provenance

- Branch: `codex/t30-m4-market`
- Base: `M3_ACCEPTED_BASE` (`9d9b3169e53bcaf0280c7480be25939b26ff9478`)
- Module implementation commit: `713f044`
- Acceptance state: ready for T40 integration; not independently declared M4 Complete
- Clean-room statement: T30 did not read or depend on `projects/legacy/src/`.

## Module-owned delivery

- `market_contracts.py`: immutable request/result and missing-value contracts.
- `market_statistics.py`: aligned two-hour UTC windows, robust distribution/volatility and confidence evidence.
- `market_repository.py`: published Catalog/Economy projection adapter with generation and mode isolation.
- `market_service.py`: radar, fixed-three-mode compare, quote-resale and flea-to-trader price-gap use cases; optional verified Loadout structure reuse.
- `market_results.py`: platform-indexed immutable Market save/export repository and delivery facade.
- `market_schema.py`: unnumbered SQL fragment and test-only installer.
- `market_command.py`: standalone argparse registration, dispatch, and rendering fragment.
- `tests/test_market_*.py` plus `tests/golden/m4-market-intelligence.json`: unit, contract, negative, persistence, golden, and performance coverage.

Illustrative argv after T40 wiring:

```text
tarkov market radar --mode pve --basis avg24h --history-days 7
tarkov market compare --basis avg24h --sort percentage_spread --loadout-result <sha256>
tarkov market price-gap --mode pve --view quote_resale --quantity 5
```

## Required T40 wiring

1. Register `MARKET_SCHEMA_SQL` as the next central migration after the integration branch's current schema head. It is `v17` only if the head is still `v16`; renumber it if another migration lands first. Do not call the test-only installer in production.
2. Extend the shared migration upgrade, rollback/failure, schema-head, and clean-install tests for the chosen migration number. Market tables and the shared platform-result index must commit atomically.
3. At the composition root, construct `PublishedMarketRepository`, `VerifiedLoadoutStructureAdapter(ResultQueryService(...))`, `MarketIntelligenceService`, and `MarketResultFacade` using the shared database/configuration objects.
4. Call `register_market_commands` from the shared parser and route the resulting namespace to `dispatch_market_command`. Use `render_market_result` while preserving the established stdout/stderr, exit-code, and global JSON/Markdown conventions.
5. Extend shared result show/list/export routing for `module='market'` by delegating payload reads to `MarketResultRepository`. Do not recompute or reinterpret a frozen payload.
6. Keep refresh/network actions outside all three Market commands. Preserve the fixed `PVE`/`PVP`/`PVPS` comparison columns, per-cell reasons, mode isolation, DataContext identities, explicit save/export, and null-with-reason behavior.
7. After integrated acceptance, update shared `docs/development/implementation-status.md`, `docs/migration/legacy-feature-parity.md`, and any shared CLI documentation. T30 intentionally did not edit these files.

## Migration notes

- The fragment creates `market_analyses`, `market_analysis_contexts`, `market_filter_presets`, and `market_history_aggregates`, including foreign keys and immutability triggers.
- Production migration ownership stays centralized; no module-local `PRAGMA user_version` update is permitted.
- Existing Economy/Catalog generations remain the authoritative facts. Market stores frozen analysis payloads and identities, not a second price source.
- Shared `platform_results` remains the only cross-module result index. The Market repository verifies both the platform seal and Market payload seal on read.
- Saved results and exports are explicit. Export destinations are no-overwrite, and combined save/export failure rolls back the database transaction.
- No dependency change, runtime fallback, network client, browser asset, GUI, resident process, or legacy import was added.

## Verification available to T40

- Static: Ruff lint/format and mypy all pass.
- Focused: `105 passed, 1330 deselected`.
- Full CLI: `1435 passed`; total coverage `95.29%`.
- Performance: 5,001-item radar case completed in `0.25s` under a `5s` assertion.
- Requirements 4/9 counterexamples, golden identities, persistence corruption/rollback, and command fragment tests are included.
- The detailed evidence and limitations are in `docs/development/m4-acceptance-draft.md`.

T40 should cherry-pick `713f044` first, then the documentation commit that contains this handoff.
