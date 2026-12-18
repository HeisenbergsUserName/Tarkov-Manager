# M5 Ritual Planner acceptance

Status: **Complete** (2026-10-05, integrated by T40).

The detailed module evidence is in [`m5-ritual-acceptance-draft.md`](m5-ritual-acceptance-draft.md). T40 assigned central schema v18, registered all Ritual routes, added schema v20 immutable tombstones and `ritual recipe create/delete` to close R6-FR-003, and connected immutable Ritual plans to shared `result list/show/export`. The optimizer now carries every acquisition route's capacity use through its bounded DP; a plan is `proven` only when the item, alternative-route and shared-capacity search is complete. Current integration evidence is recorded in [`m7-acceptance.md`](m7-acceptance.md).

The bundled rules remain `warning`/`unverified`; automatic optimization requires explicit confirmation and no unverified threshold, duration or Sacred Amulet calculation is advertised as fact.
