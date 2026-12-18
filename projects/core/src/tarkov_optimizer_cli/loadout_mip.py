"""MIP warm starts for an integer CP-SAT model. No MIP status is accepted as a proof."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from math import gcd

from ortools.sat.python import cp_model as cp


@dataclass(frozen=True)
class LinearRows:
    bounds: list[tuple[int, int]]
    rows: list[tuple[list[int], list[int], int, int]]
    objective: dict[int, int]

    def accepts(self, values: list[int]) -> bool:
        if len(values) != len(self.bounds) or any(
            not lo <= v <= hi for v, (lo, hi) in zip(values, self.bounds, strict=True)
        ):
            return False
        for keys, coeff, lo, hi in self.rows:
            if not lo <= sum(values[i] * k for i, k in zip(keys, coeff, strict=True)) <= hi:
                return False
        return True


def _linearize(model: cp.CpModel) -> LinearRows:
    proto = model.proto
    bounds = []
    for var in proto.variables:
        low, high = var.domain
        bounds.append((low, high))
    rows = []
    for con in proto.constraints:
        if con.enforcement_literal:
            raise ValueError("unexpected conditional constraint")
        if con.has_linear():
            row = con.linear
            lo, hi = row.domain
            rows.append((list(row.vars), list(row.coeffs), lo, hi))
        elif con.has_bool_or() and all(k >= 0 for k in con.bool_or.literals):
            keys = list(con.bool_or.literals)
            rows.append((keys, [1] * len(keys), 1, cp.INT_MAX))
        else:
            raise ValueError("unsupported MIP relaxation")
    obj = proto.objective
    scale = gcd(*obj.coeffs) or 1
    return LinearRows(bounds, rows, {i: k // scale for i, k in zip(obj.vars, obj.coeffs, strict=True)})


def _scip(data: LinearRows, until: float, cancelled: Callable[[], bool]) -> list[int]:
    mip = import_module("ortools.linear_solver.pywraplp")
    engine = mip.Solver.CreateSolver("SCIP")
    if engine is None:
        raise RuntimeError("SCIP unavailable")
    engine.SetNumThreads(1)
    variables = [engine.IntVar(lo, hi, "") for lo, hi in data.bounds]
    for keys, coeff, lo, hi in data.rows:
        constraint = engine.RowConstraint(
            -engine.infinity() if lo == cp.INT_MIN else lo, engine.infinity() if hi == cp.INT_MAX else hi, ""
        )
        for index, val in zip(keys, coeff, strict=True):
            constraint.SetCoefficient(variables[index], val)
    target = engine.Objective()
    for index, val in data.objective.items():
        target.SetCoefficient(variables[index], val)
    target.SetMinimization()
    remaining = until - time.monotonic()
    if remaining < 0.001 or cancelled():
        return []
    engine.SetTimeLimit(max(1, int(remaining * 1000)))
    if engine.Solve() not in (engine.OPTIMAL, engine.FEASIBLE):
        return []
    return [round(x.solution_value()) for x in variables]


def warm_start(
    model: cp.CpModel,
    seconds: float,
    cancelled: Callable[[], bool],
    diagnostics: set[str],
) -> list[int] | None:
    """Only use verified SCIP hints. The CP model and proof stay authoritative."""
    until = time.monotonic() + seconds
    if seconds <= 0 or cancelled():
        return None
    try:
        data = _linearize(model)
        hint = _scip(data, until, cancelled)
    except Exception:
        diagnostics.add("scip_unavailable")
        return None
    if hint and data.accepts(hint):
        diagnostics.add("scip_verified_hint")
        return hint
    diagnostics.add("scip_invalid_hint" if hint else "scip_no_hint")
    return None
