# Project instructions

## Scope

- Project iterations do not require backward compatibility. Use the current version's contracts. Remove obsolete code, schemas, flags, and compatibility shims when replacing or retiring features. Preserve user data through a one-time conversion when necessary, without keeping a legacy runtime or placeholder versions.
- If an update makes any previous-version content incompatible, explicitly report it in the final work summary. Identify the affected content, the impact, any conversion already performed, and any remaining user action. This reporting requirement does not require retaining backward compatibility.
- The legacy implementation was retired. Its archived frontend assets are historical reference material.
- `projects/cli/` is the clean-room CLI rewrite. Implement behavior only from `docs/requirements/`, `docs/decisions/`, approved fixtures, and independently written tests.
- Root `docs/` is the source of truth for cross-version requirements, selected decisions, migration evidence, and acceptance criteria.

## WebUI

- Design, implement, and verify the UI only for the user's local desktop environment (currently Windows, 2560 × 1440). Do not add or maintain compatibility layouts, breakpoints, device emulation, or UI test matrices for other devices, platforms, or screen sizes. If the local setup changes, target the actual new local environment.
- Use the approved [Paper Dashboard dark reference](docs/design/webui-reference/paper-dashboard/examples/04-paper-dark/index.html) for visual direction.
- Any change affecting WebUI startup or shutdown (including paths, environment, command, arguments, URL, or process lifecycle) must update the root [启动WebUI.cmd](启动WebUI.cmd) launcher and startup documentation in the same change. Verify that double-clicking starts the service, opens its listening URL in the default browser, and that “结束本机服务” closes the launcher window automatically.

## Clean-room rules

1. Do not add a dependency, import path, file copy, symlink, or runtime fallback from `projects/cli/` to `projects/legacy/src/`.
2. Treat user-supplied legacy `items/`, `config/`, and `output/` as explicit migration inputs.
3. Recreate tests from behavior contracts and hand-derived fixtures. Do not copy legacy test functions or internal object layouts.
4. Preserve PVE/PVP/PVPS isolation, explicit network actions, missing-value semantics, frozen result identities, and deterministic ordering.
5. The first release is CLI-only. Do not add HTTP, browser assets, GUI windows, global hotkeys, screen capture, or a resident background process unless a later approved requirement explicitly opens that phase.

## Verification

- Run checks from the relevant subproject directory.
- Treat the parity matrix in `docs/migration/legacy-feature-parity.md` as the feature completeness checklist.
- Record each completed milestone in `docs/development/implementation-status.md` with evidence, not intention.
