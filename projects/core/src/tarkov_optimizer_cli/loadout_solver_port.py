"""Public production-solver port and proof-bearing result contract."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from tarkov_optimizer_cli.loadout_execution import MonotonicDeadline, StopToken
from tarkov_optimizer_cli.loadout_model import ProcurementSourceKind, ProductionLoadoutModel

MAX_INT64 = 9_223_372_036_854_775_807


class ProductionSolveStatus(StrEnum):
    OPTIMAL = "OPTIMAL"
    FEASIBLE = "FEASIBLE"
    INFEASIBLE = "INFEASIBLE"
    UNKNOWN = "UNKNOWN"
    CANCELLED = "CANCELLED"


class SolverProgressPhase(StrEnum):
    MODEL = "model"
    SEARCH = "search"
    SEED = "seed"
    SCORE = "score"
    MISSING = "missing"
    COST = "cost"
    PRICE_CHECK = "price_check"
    PROOF = "proof"


@dataclass(frozen=True, slots=True)
class SolverProgress:
    phase: SolverProgressPhase
    explored_nodes: int
    incumbent_score_micro: int | None
    elapsed_ms: int


ProgressSink = Callable[[SolverProgress], None]


@dataclass(frozen=True, slots=True)
class ProductionSolveConstraints:
    budget_max_rub: int | None = None
    minimum_ergonomics_milli: int | None = None
    minimum_recoil_percentage_milli: int | None = None
    maximum_recoil_percentage_milli: int | None = None
    required_item_ids: tuple[str, ...] = ()
    excluded_item_ids: tuple[str, ...] = ()
    locked_paths: tuple[str, ...] = ()
    locked_subtree_paths: tuple[str, ...] = ()
    flea_resale_item_limit: int = 0
    allow_unpriced: bool = False
    allow_joint_preset: bool = False
    maximum_ergonomics_milli: int | None = None
    minimize_cost: bool = False
    required_item_groups: tuple[tuple[str, ...], ...] = ()

    def __post_init__(self) -> None:
        if self.budget_max_rub is not None:
            _integer(self.budget_max_rub, "budget_max_rub", 0, MAX_INT64)
        for field in (
            "minimum_ergonomics_milli",
            "maximum_ergonomics_milli",
            "minimum_recoil_percentage_milli",
            "maximum_recoil_percentage_milli",
        ):
            value = getattr(self, field)
            if value is not None:
                _integer(value, field, -MAX_INT64, MAX_INT64)
        if (
            self.minimum_ergonomics_milli is not None
            and self.maximum_ergonomics_milli is not None
            and self.minimum_ergonomics_milli > self.maximum_ergonomics_milli
        ):
            raise ValueError("minimum ergonomics cannot exceed maximum ergonomics")
        if (
            self.minimum_recoil_percentage_milli is not None
            and self.maximum_recoil_percentage_milli is not None
            and self.minimum_recoil_percentage_milli > self.maximum_recoil_percentage_milli
        ):
            raise ValueError("minimum recoil cannot exceed maximum recoil")
        _integer(self.flea_resale_item_limit, "flea_resale_item_limit", 0, 1_000_000)
        if not all(
            isinstance(flag, bool) for flag in (self.allow_unpriced, self.allow_joint_preset, self.minimize_cost)
        ):
            raise ValueError("solver policy flags must be boolean")
        if not isinstance(self.required_item_groups, tuple):
            raise ValueError("required_item_groups must be a tuple")
        groups = tuple(_canonical_ids(group, "required item group") for group in self.required_item_groups)
        object.__setattr__(self, "required_item_groups", tuple(sorted(set(groups))))
        for field in (
            "required_item_ids",
            "excluded_item_ids",
            "locked_paths",
            "locked_subtree_paths",
        ):
            canonical = _canonical_ids(getattr(self, field), field)
            object.__setattr__(self, field, canonical)
        if set(self.required_item_ids).intersection(self.excluded_item_ids):
            raise ValueError("required and excluded items must be disjoint")


@dataclass(frozen=True, slots=True)
class SensitivitySolvePoint:
    recoil_weight_milli: int
    budget_max_rub: int | None
    allow_joint_preset: bool = True

    def __post_init__(self) -> None:
        _integer(self.recoil_weight_milli, "recoil_weight_milli", 0, MAX_INT64)
        if self.budget_max_rub is not None:
            _integer(self.budget_max_rub, "budget_max_rub", 0, MAX_INT64)
        if not isinstance(self.allow_joint_preset, bool):
            raise ValueError("allow_joint_preset must be boolean")


@dataclass(frozen=True, slots=True, order=True)
class SolvedSelection:
    path: str
    item_id: str
    candidate_id: str
    reuse_instance_id: str | None
    procurement_choice_id: str | None
    procurement_batch_id: str | None
    supplied_instance_id: str | None


@dataclass(frozen=True, slots=True, order=True)
class SolvedProcurementBatch:
    batch_id: str
    source_kind: ProcurementSourceKind
    source_id: str
    cost_rub: int | None
    capacity_usage: tuple[tuple[str, int], ...]
    complete: bool
    missing_price_reason: str | None


@dataclass(frozen=True, slots=True)
class ProductionLoadoutSolution:
    solution_id: str
    selections: tuple[SolvedSelection, ...]
    selected_item_ids: tuple[str, ...]
    procurement_batches: tuple[SolvedProcurementBatch, ...]
    retained_baseline_instance_ids: tuple[str, ...]
    removed_baseline_instance_ids: tuple[str, ...]
    purchase_cost_rub: int | None
    known_purchase_cost_rub: int
    unpriced_batch_count: int
    removed_recovery_net_rub: int
    net_cost_rub: int | None
    known_net_cost_rub: int
    ergonomics_milli: int
    recoil_percentage_milli: int
    score_micro: int
    score_scale: int
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ProductionSolveResult:
    status: ProductionSolveStatus
    solution: ProductionLoadoutSolution | None
    best_bound_micro: int | None
    all_stages_optimal: bool
    candidate_complete: bool
    procurement_complete: bool
    diagnostics: tuple[str, ...]
    explored_nodes: int
    elapsed_ms: int

    @property
    def optimality_proven(self) -> bool:
        return self.status is ProductionSolveStatus.OPTIMAL and self.all_stages_optimal


class ProductionSolverPort(Protocol):
    def solve_full(
        self,
        model: ProductionLoadoutModel,
        *,
        recoil_weight_milli: int,
        constraints: ProductionSolveConstraints,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress: ProgressSink | None = None,
    ) -> ProductionSolveResult: ...

    def solve_incremental(
        self,
        model: ProductionLoadoutModel,
        *,
        recoil_weight_milli: int,
        constraints: ProductionSolveConstraints,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress: ProgressSink | None = None,
    ) -> ProductionSolveResult: ...

    def solve_sensitivity_point(
        self,
        model: ProductionLoadoutModel,
        point: SensitivitySolvePoint,
        *,
        constraints: ProductionSolveConstraints,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress: ProgressSink | None = None,
    ) -> ProductionSolveResult: ...


def _integer(value: object, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{field} is outside its supported integer range")
    return value


def _canonical_ids(values: tuple[str, ...], field: str) -> tuple[str, ...]:
    if not isinstance(values, tuple):
        raise ValueError(f"{field} must be a tuple")
    checked: list[str] = []
    for value in values:
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            raise ValueError(f"{field} must contain trimmed nonempty strings")
        checked.append(value)
    if len(set(checked)) != len(checked):
        raise ValueError(f"{field} must not contain duplicates")
    return tuple(sorted(checked))


__all__ = [
    "ProductionLoadoutSolution",
    "ProductionSolveConstraints",
    "ProductionSolveResult",
    "ProductionSolveStatus",
    "ProductionSolverPort",
    "ProgressSink",
    "SensitivitySolvePoint",
    "SolvedProcurementBatch",
    "SolvedSelection",
    "SolverProgress",
    "SolverProgressPhase",
]
