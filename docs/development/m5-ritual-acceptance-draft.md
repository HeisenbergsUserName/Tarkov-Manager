# M5 Ritual Planner acceptance draft

## Scope and verdict

T31 implements the module-owned M5 Ritual vertical slice on branch
`codex/t31-m5-ritual`, based on `M3_ACCEPTED_BASE`
(`9d9b3169e53bcaf0280c7480be25939b26ff9478`). This is a T40-ready module
delivery, not a claim that M5 is globally integrated or released.

The delivered rule asset is deliberately `warning` / `unverified`. Its candidate
thresholds and possible durations are planning data only. It has no approved
external evidence URL, automatic Sacred Amulet calculation is disabled, and every
automatic optimization requires `--confirm-warning-rules`. T31 therefore does not
claim that unverified game rules are accurate.

T31 did not read, import, copy, adapt, link, or execute the frozen legacy project or
any Cultist Circle implementation. It used requirement 6, product design section
15, decisions C-01 through C-16, approved repository fixtures, and independently
written tests.

## Delivered contracts

- `ritual optimize`: freezes one mode-specific Catalog/Economy/Profile/rules
  context, excludes missing or unsupported evidence, uses integer RUB, and returns
  one preferred solution plus at most five stable multiset alternatives.
- The bounded DP ranks complete solutions by complete acquisition cost, target
  overage, slot count, and stable item multiset. It reports `proven` only after the
  bounded search completes and all selected acquisition routes are proven.
- Price policies are explicit: minimum complete acquisition, flea last-low, flea
  24-hour average, trader cash, or per-item manual override. Trader-cash mode does
  not admit barter routes. Missing values are never coerced to zero.
- Owned-item opportunity cost is the default; sunk cost requires an explicit
  request and is part of the frozen context identity.
- Saved plans are immutable, content addressed, self-check their `planId`, bind the
  full computation context and reviewed rules hash, and publish a module `ritual`
  platform result for T40 result routing.
- `ritual recipe list|show|create-copy` and versioned JSON
  `ritual import --dry-run|--apply` use canonical item multisets. Unknown items,
  unsupported rules, duplicate ids, invalid integers, and mid-transaction failures
  block the whole import.
- `ritual start|complete|cancel|history` enforces at most one active record per
  mode, explicit UTC, user-confirmed duration, terminal-state idempotence, and
  immutable history. Start freezes the plan; completion freezes reward evidence.
- Reward ROI is emitted only when every reward has a complete frozen valuation.
  Missing reward prices remain explicit and do not enter aggregate ROI as zero.
- `ritual clone --target-mode ...` copies only the item structure, requires a
  different target mode and explicit target rules, then reprices against the target
  mode's current frozen Economy generation. The source plan is not modified.
- All paths are local and foreground. No command performs an implicit network
  action, creates a GUI/background service, or mutates Economy/Catalog facts.

## Requirement-to-test evidence

| Contract | Independent evidence |
|---|---|
| Reviewed/versioned rules and warning confirmation | manifest hash-drift, malformed asset, illegal status/mode/tier/bonus/duration, retired/missing rules tests |
| Golden and threshold boundaries | hand-derived `ritual_m5_golden.json`, existing threshold golden, 350001 and 400000 exact boundaries |
| Deterministic optimality | reversed candidate-order oracle, fixed 2 + fill 3, repeat/slot/state/time limits, stable alternatives |
| Cost/evidence semantics | five price policies, trader-cash barter exclusion, owned opportunity/sunk cost, missing base/cost/depth/global-disable exclusions |
| Mode isolation and clone | PVE/PVP/PVPS frozen identities, target reprice, same-mode and missing-target-evidence rejection |
| Lifecycle and UTC | active uniqueness, start-before-plan, non-UTC, reverse completion/cancel, terminal conflicts and database immutability |
| Frozen reward/history | trader/flea valuation choice, missing-price ROI, current-price mutation after completion, aggregate history fixture |
| Atomic persistence/import | schema-install rollback, import dry-run/apply/replay, unknown-item block, foreign-key mid-import rollback |
| CLI/presenter fragment | every T31 route, full argv identity mapping, malformed file/JSON, duplicate/overflow arguments, shared human/JSON projection |
| Performance | two deterministic solves over 200 candidates must complete within 5 seconds on the acceptance host |

## Verification evidence

Run from `projects/cli` unless stated otherwise:

```text
uv lock --check                                      PASS
uv sync --frozen                                     PASS
baseline excluding new ritual tests                  1331 passed in 813.11s
focused ritual suite                                 104 passed in 164.10s
focused branch-aware coverage                        96% (1646 statements, 522 branches)
200-candidate forward/reverse performance call       0.03s (limit 5s)
full project suite                                   1435 passed in 1472.44s
full project branch-aware coverage                   95.19% (required 95%)
ruff check .                                         PASS
ruff format --check .                                PASS (145 files)
mypy --no-incremental src tests                      PASS (144 source files)
uv build --wheel                                     PASS
wheel contents                                       PASS (both ritual JSON assets included)
clean-room tests and forbidden-import scan           PASS
LF-normalized design/M3 golden validators            PASS
git diff --check                                     PASS
```

The checked-out Windows golden files are CRLF and the shared manifest hashes are
for LF bytes, so both validators fail on raw working-tree bytes. A disposable
`M3_ACCEPTED_BASE` archive was LF-normalized without touching shared fixtures; there
`validate_design_artifacts.py` and `validate_m3_golden.py` both passed. This is an
inherited checkout/hash issue, not a T31 fixture change.

Implementation/test commit:
`d96fcf7` (`feat(ritual): implement M5 planner work package`).

## Explicit limitations and T40 gates

- Candidate thresholds/durations are not verified game facts. Do not relabel the
  bundled ruleset `active` or `verified` without a separately reviewed evidence
  change and new version/hash.
- Sacred Amulet percentage, rounding stage, and skill effects remain disabled.
- No current-price revaluation view is exposed in T31. Frozen completion valuation
  is the authoritative history value.
- T31 intentionally does not edit the root parser, central migration registry,
  global result show/export routing, parity matrix, or implementation status.
- Root CLI end-to-end behavior and upgrades from every supported database version
  remain T40 acceptance obligations after integration.
