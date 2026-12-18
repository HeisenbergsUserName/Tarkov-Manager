# T31 — M5 Cultist Ritual Planner CLI

## Goal

Implement a native Ritual module inspired only by Cultist Circle behavior: exact/local planning, recipes, active ritual lifecycle and history, all backed by reviewed versioned rules and shared Economy costs.

## Base and dependencies

- Branch from `M3_ACCEPTED_BASE`.
- Read requirement 6, product design section 15, decisions C-01～C-16 and Ritual golden.
- Do not inspect/copy Cultist Circle implementation; use only recorded behavior contracts.

## Exclusive write scope

- new `ritual_*` rules/domain/solver/application/repository/presenter/command fragments;
- reviewed built-in rule assets and independent golden;
- ritual tests and M5 docs;
- module migration fragment/proposal.

Do not edit shared `cli.py`, central migration registry, Economy algorithms, Market/Scanner files or global status; T40 integrates shared files.

## Required commands

```text
ritual optimize
ritual recipe list|show|create-copy
ritual start|complete|cancel
ritual history
ritual import --dry-run/--apply
ritual clone --target-mode ...
```

Exact names may follow requirement 6, but every parity action must have one unambiguous CLI route.

## Rules and solver

- versioned, manually reviewed ruleset with evidence status;
- up to the approved slot/count semantics, exclusions, pinned/fixed items and mode isolation;
- base-value threshold and Sacred Amulet behavior only when verified by the ruleset;
- weapon/variable-state items excluded from exact optimization unless explicitly supported;
- default complete acquisition cost; owned/override semantics enter plan identity;
- bounded enumeration/DP or independently justified solver;
- proven only when optimum is actually proven; return stable alternative multisets.

## Lifecycle

- at most one active ritual per mode;
- UTC timestamps and user-confirmed duration;
- start freezes plan/rule/economic estimate;
- complete freezes reward evidence and ROI; current-price revaluation is a separate view;
- cancel preserves history and creates no reward;
- cross-mode clone copies item structure only and forces target reprice/rules.

## Tests

Ritual golden, threshold-minus-one, duplicate/slot limits, exclusions/pinned, missing base/cost, mode clone, active uniqueness, time boundaries, cancel/complete idempotence, import rollback, frozen history and deterministic alternatives.

## Completion definition

Module-owned rules, solver, persistence and command fragments pass all static/golden/focused tests; M5 acceptance draft and exact T40 migration/registration instructions are supplied. No unverified game rule is presented as fact.
