# T30 — M4 Market Intelligence

## Goal

Implement Market Radar, PVE/PVP/PVPS comparison and price-gap analysis as one non-overlapping module that reuses Catalog/Economy/Loadout facts instead of reimplementing pricing or optimization.

## Base and dependencies

- Branch from `M3_ACCEPTED_BASE`.
- Read requirements 4 and 9, market/three-mode/price-gap detailed designs, decisions M-01～M-09/E-05～E-08 and parity rows.
- Consume only public frozen Catalog/Economy/Loadout Result DTOs.

## Exclusive write scope

- new `market_*` domain/application/repository/presenter/command-fragment modules;
- market-focused tests, golden and M4 docs;
- a module migration fragment/proposal for market-owned tables.

Do not edit shared `cli.py`, central migration registry, Economy formulas, Loadout services or global status/parity; T40 integrates shared files.

## Required commands

- `market radar`：single-mode snapshot/history/confidence/filter/sort with explicit data selection;
- `market compare`：fixed PVE/PVP/PVPS columns, optional immutable Loadout input, aligned UTC evidence;
- `market price-gap`：flea-sale and trader-resale exits, fees, buy limits, recommended exit and stable ranking;
- explicit save/export through Result ports where approved.

## Invariants

- no implicit refresh/network;
- a missing mode remains missing with reason, never zero or copied data;
- comparison uses one declared common time window and reports skew;
- historical/live evidence layers are distinct;
- fixed Loadout comparison independently resolves routes per mode and does not invent undefined overall rankings;
- formulas and filters are versioned and deterministic;
- result identity includes all generations, filters, policies and rules.

## Persistence

Own only market analyses, filter presets and history aggregates. Raw Economy evidence remains Economy-owned. Define migration SQL with foreign keys/context identities and immutable saved analyses; do not register it in shared migration code.

## Tests

All requirement 4/9 acceptance cases, missing one/two modes, stale/skewed history, null semantics, batch/fee rounding, both exits, tie sorting, saved-filter identity, immutable result/export and no-network CLI fragment behavior.

## Completion definition

All three command fragments and repositories pass static/golden/focused tests, module results are context-complete, and an M4 acceptance draft plus integration instructions are ready for T40. Only post-integration evidence may mark M4 Complete.
