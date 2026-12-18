# Legacy retirement assessment for CLI v1

The following assessment records the state on 2026-10-05. On 2026-12-06 the user authorized retirement of the entire frozen project after archiving its [five frontend assets](archive/legacy-webui-frontend.zip). The archive entries and original file sizes were verified before removal.

## Exact tracked inventory

The exact inventory is the Git tree `1bcdff68c265820ea9d2aea40c18815236e97e4e` at `projects/legacy`. Reproduce it without opening file contents:

```powershell
git rev-parse HEAD:projects/legacy
git ls-tree -r -l HEAD -- projects/legacy
git status --short -- projects/legacy
```

At assessment time the tree contained 2,956 tracked files totaling 59,167,649 bytes, and `git status --short -- projects/legacy` reported no changes. The metadata-only breakdown was:

| Area | Files | Bytes |
|---|---:|---:|
| `config` | 1 | 607 |
| `docs` | 6 | 312,333 |
| `items` | 2,842 | 57,008,295 |
| root files (`Prompt.md`, `README.md`, launchers and manifests) | 6 | 159,441 |
| `src` | 61 | 1,169,239 |
| `tests` | 40 | 517,734 |

T40 did not read or execute legacy source, tests, config, items or output. The inventory is deliberately derived from Git object metadata only.

## Dependency boundary

- The CLI v1 wheel has no third-party runtime dependencies and contains its reviewed Ritual and Scanner resources.
- `projects/cli` has no import, symlink, package dependency or runtime fallback to `projects/legacy`; `test_clean_room.py` enforces this boundary.
- Legacy internal dependencies were not re-audited because doing so would require reading the frozen project and is outside the T40 clean-room authorization.
- No user config, output or external legacy data is needed for `tarkov about`, database initialization, Market/Ritual/Scanner registration or package startup.

## Recommended keep/archive/delete list

| Disposition | Exact scope | Recommendation |
|---|---|---|
| Keep | Entire tracked tree `projects/legacy` at tree id `1bcdff68c265820ea9d2aea40c18815236e97e4e` | Keep frozen and read-only through CLI v1 review; it remains historical evidence. |
| Archive candidate | The same entire tree as one immutable unit, never selected subdirectories | Only after separate user approval; record archive hash and verify extraction before considering any further action. |
| Delete | Empty set | Do not delete any legacy file or user data. A future deletion proposal requires a new exact manifest and explicit authorization after archive review. |

No legacy file was moved, archived, modified or deleted during M7.
