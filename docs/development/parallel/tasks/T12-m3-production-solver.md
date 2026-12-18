# T12 — M3 production solver and reachable model

## Goal

Implement the production Loadout model projector and solver adapter for realistic Catalog graphs while keeping current exhaustive solvers as independent small-graph oracles.

## Base and dependencies

- Branch from `PARALLEL_BASE_M3`.
- Implement the solver semantics frozen in `shared-architecture.md`.
- Read requirements 1, 2, 3 and 8; decisions E-02/E-03/L-02/L-05/L-09/L-10; all M3 solver/procurement golden files.

## Exclusive write scope

- new reachable graph/model DTO modules;
- new solver port/adapter modules and tests;
- existing `loadout_solver.py` and `loadout_incremental_solver.py` only for oracle-facing fixes/tests, not replacement;
- dependency files only if a solver dependency is explicitly approved and documented.

Do not edit `cli.py`, migrations, Catalog publisher, application kernel, Result repository or status docs.

## Required capabilities

- from-zero and defaultPreset incremental models;
- slot activation, required/allowed/excluded and item/category/slot conflicts;
- global disabled and Profile availability;
- complete multi-route acquisition, shared capacities and unique procurement batches;
- budget/attribute/lock hard constraints;
- strict staged objective and deterministic tie-breaks;
- sensitivity point solve and sensitivity-only joint preset source;
- deadline, cancellation and progress;
- OPTIMAL/FEASIBLE/INFEASIBLE/UNKNOWN/CANCELLED with proof metadata.

Candidate or route truncation must be explicit and prevents an exact optimality claim. Missing routes cannot become zero cost.

## Dependency decision

Do not silently add OR-Tools or another package. If an external solver is required, verify its current official Python/Windows support, record the choice and license, update `pyproject.toml`/lock in isolated commits, and obtain any required installation/network approval. A temporary fallback cannot be labeled production merely because tests pass.

## Tests and performance

- differential tests against current oracles on many small generated graphs;
- every M3 solver golden;
- infeasible/budget-minus-one/capacity/conflict/lock/missing route cases;
- deterministic results under input permutations;
- FEASIBLE/UNKNOWN/cancel/deadline proof honesty;
- realistic published Catalog benchmark on the supported machine, with model-size and elapsed evidence.

## Completion definition

The adapter satisfies the full port, passes differential/golden tests, returns honest proof states, respects deadline/cancel and meets an evidence-backed local performance threshold. No CLI or result persistence is added.

## Integration handoff

Provide public port implementation, dependency/lock changes, benchmark fixture and results, commit SHAs, supported limits and known solver gaps for T20～T23.
