# Documentation map

- `architecture/`: target product boundaries and the CLI clean-room architecture.
- `decisions/`: all 100 selected decisions, their implementation-readiness ledger and the interactive review report.
- `requirements/contracts/`: accepted behavior contracts for legacy requirements 1–4, clean-room CLI requirements 5–9, and the [local WebUI](requirements/contracts/requirement-10-local-webui.md).
- `requirements/designs/`: detailed behavior designs used as clean-room input.
- `migration/`: legacy feature parity and repository/resource movement evidence.
- `development/`: implementation rules, roadmap, status and acceptance records.
- [Shared core](../projects/core/README.md) describes the Windows WebUI, headless CLI and Linux application boundaries.
- [Linux server](../projects/server/README.md) covers deployment, public snapshots, 30-day market history and verification. [Traffic monitoring](../tools/linux-traffic/README.md) has its own service and storage.

The legacy implementation has been retired. Its [frontend asset archive](migration/archive/legacy-webui-frontend.zip) and the migration records preserve historical reference material.

Implementation starts from [`architecture/cli-clean-room-design.md`](architecture/cli-clean-room-design.md),
[`architecture/database-ownership.md`](architecture/database-ownership.md),
[`decisions/decision-readiness.md`](decisions/decision-readiness.md) and
[`development/m0-acceptance.md`](development/m0-acceptance.md). Future HTTP/desktop sections in the broader product document are not part of CLI v1.
