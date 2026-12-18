# M4 Market Intelligence acceptance

Status: **Complete** (2026-10-05, integrated by T40).

The detailed module evidence is in [`m4-acceptance-draft.md`](m4-acceptance-draft.md). T40 registered the three root commands, assigned central schema v17, connected immutable Market results to shared `result list/show/export`, and reran the integrated Market, shared CLI, migration, golden and performance gates. The release review's shared-limit counterexample is now an acceptance test: fixed structures use a single Pareto joint-procurement search, share every static route capacity, and keep independently resolved per-node reference routes. Radar and comparison cells also expose the required 24-hour low/high, 48-hour change, trader acquisition/sale, flea-depth and source-time facts. Current integration evidence is recorded in [`m7-acceptance.md`](m7-acceptance.md).

Accepted product limits remain explicit: commands never refresh implicitly; source-skew threshold is uncalibrated and therefore reported rather than fabricated; fixed PVE/PVP/PVPS missing values remain null/typed and never cross-fill.
