"""Pure result-lifecycle policies for immutable loadout results."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from tarkov_optimizer_cli.economy_repository import ComputationContext


class LifecyclePolicyError(ValueError):
    """Fail-closed lifecycle error with a stable machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


class ResultSource(StrEnum):
    OPTIMIZE = "optimize"
    MANUAL_EDIT = "manual_edit"
    REPRICE = "reprice"
    DERIVE = "derive"
    SUBSTITUTE = "substitute"


class SaveStatus(StrEnum):
    SAVED = "SAVED"
    REJECTED = "REJECTED"
    INFEASIBLE = "INFEASIBLE"


class OpenStatus(StrEnum):
    CURRENT_VALID = "CURRENT_VALID"
    STALE_READ_ONLY = "STALE_READ_ONLY"
    INVALID_READ_ONLY = "INVALID_READ_ONLY"


@dataclass(frozen=True, slots=True)
class LoadoutResult:
    result_id: str
    source: ResultSource
    structure_id: str
    context: ComputationContext
    budget_max_rub: int | None
    actual_cost_rub: int
    valid: bool
    violation_codes: tuple[str, ...]
    overage_rub: int
    parent_result_id: str | None = None

    def __post_init__(self) -> None:
        _stable_id(self.result_id, "result_id")
        _stable_id(self.structure_id, "structure_id")
        if not isinstance(self.context, ComputationContext):
            raise LifecyclePolicyError("context_invalid", "context must be the shared ComputationContext")
        if not isinstance(self.source, ResultSource):
            raise LifecyclePolicyError("source_invalid", "source must be a ResultSource")
        if self.budget_max_rub is not None:
            _nonnegative_integer(self.budget_max_rub, "budget_max_rub")
        _nonnegative_integer(self.actual_cost_rub, "actual_cost_rub")
        _nonnegative_integer(self.overage_rub, "overage_rub")
        if isinstance(self.valid, bool) is False:
            raise LifecyclePolicyError("valid_invalid", "valid must be a boolean")
        if self.parent_result_id is not None:
            _stable_id(self.parent_result_id, "parent_result_id")
        if len(self.violation_codes) != len(set(self.violation_codes)):
            raise LifecyclePolicyError("violation_codes_duplicate", "violation codes must be unique")
        for code in self.violation_codes:
            _stable_id(code, "violation code")
        if self.valid and (self.violation_codes or self.overage_rub):
            raise LifecyclePolicyError("valid_result_has_violation", "valid results cannot carry violations")
        if not self.valid and self.violation_codes != ("budget_exceeded",):
            raise LifecyclePolicyError(
                "invalid_result_violation_unsupported",
                "the only supported invalid result is an explicit budget_exceeded manual edit",
            )
        expected_overage = _overage(self.actual_cost_rub, self.budget_max_rub)
        if self.overage_rub != expected_overage:
            raise LifecyclePolicyError("overage_mismatch", "overage_rub does not match cost and budget")
        if not self.valid and (self.source is not ResultSource.MANUAL_EDIT or expected_overage == 0):
            raise LifecyclePolicyError(
                "invalid_result_source_unsupported",
                "only an over-budget manual edit may be stored invalid",
            )
        if (
            self.source in (ResultSource.REPRICE, ResultSource.DERIVE, ResultSource.SUBSTITUTE)
            and self.parent_result_id is None
        ):
            raise LifecyclePolicyError("parent_required", "derived results require a parent_result_id")
        if self.source in (ResultSource.OPTIMIZE, ResultSource.MANUAL_EDIT) and self.parent_result_id is not None:
            raise LifecyclePolicyError("parent_forbidden", "initial results cannot have a parent_result_id")

    @property
    def eligible_as_valid_optimizer_input(self) -> bool:
        return self.valid


@dataclass(frozen=True, slots=True)
class SaveDecision:
    status: SaveStatus
    result: LoadoutResult | None
    reason: str | None
    published_result_count: int

    def __post_init__(self) -> None:
        if self.status is SaveStatus.SAVED:
            if self.result is None or self.reason is not None or self.published_result_count != 1:
                raise LifecyclePolicyError("save_decision_invalid", "SAVED must contain exactly one result")
        elif self.result is not None or self.reason is None or self.published_result_count != 0:
            raise LifecyclePolicyError("save_decision_invalid", "non-SAVED decisions cannot publish a result")


@dataclass(frozen=True, slots=True)
class OpenResultView:
    result: LoadoutResult
    status: OpenStatus
    read_only: bool
    stale: bool
    may_claim_current_valid: bool
    requires_revalidation: bool


def decide_initial_save(
    *,
    result_id: str,
    source: ResultSource,
    structure_id: str,
    context: ComputationContext,
    budget_max_rub: int | None,
    actual_cost_rub: int,
    complete_tree: bool,
    allow_violation_save: bool = False,
) -> SaveDecision:
    """Apply strict ordinary-optimization and explicit manual-save policy."""
    if source not in (ResultSource.OPTIMIZE, ResultSource.MANUAL_EDIT):
        raise LifecyclePolicyError("initial_source_invalid", "initial save source must be optimize or manual_edit")
    _validate_save_inputs(result_id, structure_id, budget_max_rub, actual_cost_rub, complete_tree, allow_violation_save)
    overage = _overage(actual_cost_rub, budget_max_rub)
    if source is ResultSource.OPTIMIZE and overage:
        return SaveDecision(SaveStatus.INFEASIBLE, None, "budget_exceeded", 0)
    if source is ResultSource.MANUAL_EDIT and overage:
        if not complete_tree:
            return SaveDecision(SaveStatus.REJECTED, None, "complete_tree_required", 0)
        if not allow_violation_save:
            return SaveDecision(SaveStatus.REJECTED, None, "allow_violation_save_required", 0)
        result = LoadoutResult(
            result_id=result_id,
            source=source,
            structure_id=structure_id,
            context=context,
            budget_max_rub=budget_max_rub,
            actual_cost_rub=actual_cost_rub,
            valid=False,
            violation_codes=("budget_exceeded",),
            overage_rub=overage,
        )
        return SaveDecision(SaveStatus.SAVED, result, None, 1)
    if not complete_tree:
        return SaveDecision(SaveStatus.REJECTED, None, "complete_tree_required", 0)
    result = LoadoutResult(
        result_id=result_id,
        source=source,
        structure_id=structure_id,
        context=context,
        budget_max_rub=budget_max_rub,
        actual_cost_rub=actual_cost_rub,
        valid=True,
        violation_codes=(),
        overage_rub=0,
    )
    return SaveDecision(SaveStatus.SAVED, result, None, 1)


def create_derived_result(
    parent: LoadoutResult,
    *,
    result_id: str,
    source: ResultSource,
    context: ComputationContext,
    actual_cost_rub: int,
    structure_id: str | None = None,
) -> LoadoutResult:
    """Create an immutable child result for reprice or explicit derivation."""
    if source not in (ResultSource.REPRICE, ResultSource.DERIVE, ResultSource.SUBSTITUTE):
        raise LifecyclePolicyError("derived_source_invalid", "derived source must be reprice, derive or substitute")
    if not parent.eligible_as_valid_optimizer_input:
        raise LifecyclePolicyError("parent_not_valid", "invalid results cannot be used as a valid derivation parent")
    if context.mode != parent.context.mode:
        raise LifecyclePolicyError(
            "derived_mode_mismatch",
            "reprice and derive cannot cross game-mode boundaries",
        )
    _stable_id(result_id, "result_id")
    if result_id == parent.result_id:
        raise LifecyclePolicyError("result_id_reused", "derived result_id must differ from its parent")
    _nonnegative_integer(actual_cost_rub, "actual_cost_rub")
    child_structure_id = parent.structure_id if structure_id is None else _stable_id(structure_id, "structure_id")
    if source is ResultSource.REPRICE and child_structure_id != parent.structure_id:
        raise LifecyclePolicyError("reprice_structure_changed", "reprice must preserve structure identity")
    if source in (ResultSource.DERIVE, ResultSource.SUBSTITUTE) and structure_id is None:
        raise LifecyclePolicyError(
            "derive_structure_required", "derive and substitute require an explicit structure_id"
        )
    if _overage(actual_cost_rub, parent.budget_max_rub):
        raise LifecyclePolicyError(
            "budget_exceeded",
            "reprice and derive cannot create an implicit invalid over-budget result",
        )
    return LoadoutResult(
        result_id=result_id,
        source=source,
        structure_id=child_structure_id,
        context=context,
        budget_max_rub=parent.budget_max_rub,
        actual_cost_rub=actual_cost_rub,
        valid=True,
        violation_codes=(),
        overage_rub=0,
        parent_result_id=parent.result_id,
    )


def open_result(result: LoadoutResult, target_context: ComputationContext) -> OpenResultView:
    """Project an immutable result into a current or explicitly read-only view."""
    stale = result.context != target_context
    if stale:
        return OpenResultView(result, OpenStatus.STALE_READ_ONLY, True, True, False, True)
    if not result.valid:
        return OpenResultView(result, OpenStatus.INVALID_READ_ONLY, True, False, False, False)
    return OpenResultView(result, OpenStatus.CURRENT_VALID, False, False, True, False)


def _validate_save_inputs(
    result_id: object,
    structure_id: object,
    budget_max_rub: object,
    actual_cost_rub: object,
    complete_tree: object,
    allow_violation_save: object,
) -> None:
    _stable_id(result_id, "result_id")
    _stable_id(structure_id, "structure_id")
    if budget_max_rub is not None:
        _nonnegative_integer(budget_max_rub, "budget_max_rub")
    _nonnegative_integer(actual_cost_rub, "actual_cost_rub")
    if not isinstance(complete_tree, bool):
        raise LifecyclePolicyError("complete_tree_invalid", "complete_tree must be a boolean")
    if not isinstance(allow_violation_save, bool):
        raise LifecyclePolicyError("allow_violation_save_invalid", "allow_violation_save must be a boolean")


def _overage(actual_cost_rub: int, budget_max_rub: int | None) -> int:
    if budget_max_rub is None:
        return 0
    return max(0, actual_cost_rub - budget_max_rub)


def _stable_id(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise LifecyclePolicyError("stable_id_invalid", f"{field_name} must be a non-empty stable string")
    return value


def _nonnegative_integer(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise LifecyclePolicyError("integer_invalid", f"{field_name} must be a nonnegative integer")
    return value
