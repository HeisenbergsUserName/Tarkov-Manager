"""Frozen, presentation-neutral requests for the six Loadout use cases."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from tarkov_optimizer_cli.economy_sell import flea_fee_discount
from tarkov_optimizer_cli.loadout_sensitivity import LOG_MAX_TENTHS, LOG_MIN_TENTHS
from tarkov_optimizer_cli.loadout_snapshot import SnapshotCapabilityProfile, SnapshotSelector

MAX_APPLICATION_INTEGER = 9_223_372_036_854_775_807


class LoadoutCommand(StrEnum):
    OPTIMIZE = "optimize"
    PRESET = "preset"
    REPRICE = "reprice"
    SUBSTITUTE = "substitute"
    SENSITIVITY = "sensitivity"
    HEAD = "head"


class ExportFormat(StrEnum):
    JSON = "json"
    MARKDOWN = "markdown"


class FleaPriceBasis(StrEnum):
    ROBUST_24H_MEAN = "robust_24h_mean"
    LATEST_MARKET = "latest_market"


class RootProcurementPolicy(StrEnum):
    """Whether a from-zero optimization owns or purchases its root weapon."""

    OWNED = "owned"
    INCLUDE = "include"


@dataclass(frozen=True, slots=True)
class SaveRequest:
    """An explicit immutable-result write; absence means no database write."""

    idempotency_key: str

    def __post_init__(self) -> None:
        _stable(self.idempotency_key, "idempotency_key")

    def to_dict(self) -> dict[str, object]:
        return {"requested": True, "idempotencyKey": self.idempotency_key}


@dataclass(frozen=True, slots=True, order=True)
class ExportRequest:
    """An explicit new-file export. Concrete adapters must never overwrite."""

    format: ExportFormat
    target: str

    def __post_init__(self) -> None:
        if not isinstance(self.format, ExportFormat):
            raise ValueError("export format must be an ExportFormat")
        _stable(self.target, "export target")
        if "\x00" in self.target:
            raise ValueError("export target cannot contain NUL")

    def to_dict(self) -> dict[str, object]:
        return {"format": self.format.value, "target": self.target, "overwrite": False}


@dataclass(frozen=True, slots=True)
class OutputOptions:
    save: SaveRequest | None = None
    exports: tuple[ExportRequest, ...] = ()

    def __post_init__(self) -> None:
        if self.save is not None and not isinstance(self.save, SaveRequest):
            raise ValueError("save must be a SaveRequest")
        if not isinstance(self.exports, tuple) or not all(isinstance(row, ExportRequest) for row in self.exports):
            raise ValueError("exports must be a tuple of ExportRequest")
        normalized = tuple(sorted(self.exports, key=lambda row: (row.target, row.format.value)))
        if len({row.target for row in normalized}) != len(normalized):
            raise ValueError("export targets must be unique")
        if normalized and self.save is None:
            raise ValueError("exports require an explicit save in the producing command")
        object.__setattr__(self, "exports", normalized)

    @property
    def requested(self) -> bool:
        return self.save is not None or bool(self.exports)

    def to_dict(self) -> dict[str, object]:
        return {
            "save": {"requested": False} if self.save is None else self.save.to_dict(),
            "exports": [row.to_dict() for row in self.exports],
        }


@dataclass(frozen=True, slots=True, order=True)
class AttributeConstraint:
    name: str
    minimum_milli: int | None = None
    maximum_milli: int | None = None

    def __post_init__(self) -> None:
        _stable(self.name, "attribute name")
        if self.minimum_milli is None and self.maximum_milli is None:
            raise ValueError("attribute constraint requires a minimum or maximum")
        if self.minimum_milli is not None:
            _integer(self.minimum_milli, "attribute minimum", -MAX_APPLICATION_INTEGER)
        if self.maximum_milli is not None:
            _integer(self.maximum_milli, "attribute maximum", -MAX_APPLICATION_INTEGER)
        if (
            self.minimum_milli is not None
            and self.maximum_milli is not None
            and self.minimum_milli > self.maximum_milli
        ):
            raise ValueError("attribute minimum cannot exceed maximum")

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "minimumMilli": self.minimum_milli, "maximumMilli": self.maximum_milli}


@dataclass(frozen=True, slots=True)
class LoadoutConstraints:
    budget_max_rub: int | None = None
    required_item_ids: tuple[str, ...] = ()
    excluded_item_ids: tuple[str, ...] = ()
    required_category_ids: tuple[str, ...] = ()
    excluded_category_ids: tuple[str, ...] = ()
    attribute_constraints: tuple[AttributeConstraint, ...] = ()
    allow_unpriced: bool = False
    allow_sights: bool = False

    def __post_init__(self) -> None:
        if self.budget_max_rub is not None:
            _integer(self.budget_max_rub, "budget_max_rub", 0)
        for field_name in (
            "required_item_ids",
            "excluded_item_ids",
            "required_category_ids",
            "excluded_category_ids",
        ):
            object.__setattr__(self, field_name, _ids(getattr(self, field_name), field_name))
        if set(self.required_item_ids) & set(self.excluded_item_ids):
            raise ValueError("required and excluded items must not overlap")
        if set(self.required_category_ids) & set(self.excluded_category_ids):
            raise ValueError("required and excluded categories must not overlap")
        if not isinstance(self.attribute_constraints, tuple) or not all(
            isinstance(row, AttributeConstraint) for row in self.attribute_constraints
        ):
            raise ValueError("attribute_constraints must be a tuple of AttributeConstraint")
        attributes = tuple(sorted(self.attribute_constraints))
        if len({row.name for row in attributes}) != len(attributes):
            raise ValueError("attribute constraint names must be unique")
        if not isinstance(self.allow_unpriced, bool):
            raise ValueError("allow_unpriced must be a boolean")
        if not isinstance(self.allow_sights, bool):
            raise ValueError("allow_sights must be a boolean")
        object.__setattr__(self, "attribute_constraints", attributes)

    def to_dict(self) -> dict[str, object]:
        return {
            "budgetMaxRUB": self.budget_max_rub,
            "requiredItemIds": list(self.required_item_ids),
            "excludedItemIds": list(self.excluded_item_ids),
            "requiredCategoryIds": list(self.required_category_ids),
            "excludedCategoryIds": list(self.excluded_category_ids),
            "attributeConstraints": [row.to_dict() for row in self.attribute_constraints],
            "allowUnpriced": self.allow_unpriced,
            "allowSights": self.allow_sights,
        }


@dataclass(frozen=True, slots=True)
class OptimizeSpec:
    root_item_id: str
    constraints: LoadoutConstraints = field(default_factory=LoadoutConstraints)
    recoil_weight_milli: int = 3000
    objective_version: str = "loadout-objective-v1"

    def __post_init__(self) -> None:
        _stable(self.root_item_id, "root_item_id")
        if not isinstance(self.constraints, LoadoutConstraints):
            raise ValueError("constraints must be LoadoutConstraints")
        _integer(self.recoil_weight_milli, "recoil_weight_milli", 0)
        _stable(self.objective_version, "objective_version")

    def to_dict(self) -> dict[str, object]:
        return {
            "buildMode": "full",
            "rootItemId": self.root_item_id,
            "constraints": self.constraints.to_dict(),
            "recoilWeightMilli": self.recoil_weight_milli,
            "objectiveVersion": self.objective_version,
        }


@dataclass(frozen=True, slots=True)
class RecoveryPolicy:
    flea_resale_item_limit: int = 0
    flea_price_basis: FleaPriceBasis = FleaPriceBasis.ROBUST_24H_MEAN
    deduct_flea_fee: bool = True
    intelligence_center_level: int = 0
    hideout_management_level: int = 0

    def __post_init__(self) -> None:
        _integer(self.flea_resale_item_limit, "flea_resale_item_limit", 0)
        if not isinstance(self.flea_price_basis, FleaPriceBasis):
            raise ValueError("flea_price_basis must be a FleaPriceBasis")
        flea_fee_discount(self.intelligence_center_level, self.hideout_management_level)
        if not isinstance(self.deduct_flea_fee, bool):
            raise ValueError("recovery flags must be booleans")
        if not self.deduct_flea_fee:
            raise ValueError("deduct_flea_fee must remain true")

    def to_dict(self) -> dict[str, object]:
        return {
            "traderPolicy": "highest_rub",
            "fleaResaleItemLimit": self.flea_resale_item_limit,
            "fleaPriceBasis": self.flea_price_basis.value,
            "deductFleaFee": self.deduct_flea_fee,
            "intelligenceCenterLevel": self.intelligence_center_level,
            "hideoutManagementLevel": self.hideout_management_level,
        }


@dataclass(frozen=True, slots=True)
class PresetSpec:
    root_item_id: str
    preset_id: str
    constraints: LoadoutConstraints = field(default_factory=LoadoutConstraints)
    recoil_weight_milli: int = 3000
    locked_paths: tuple[str, ...] = ()
    locked_subtree_paths: tuple[str, ...] = ()
    recovery: RecoveryPolicy = field(default_factory=RecoveryPolicy)
    objective_version: str = "loadout-objective-v1"

    def __post_init__(self) -> None:
        _stable(self.root_item_id, "root_item_id")
        _stable(self.preset_id, "preset_id")
        if not isinstance(self.constraints, LoadoutConstraints):
            raise ValueError("constraints must be LoadoutConstraints")
        _integer(self.recoil_weight_milli, "recoil_weight_milli", 0)
        object.__setattr__(self, "locked_paths", _ids(self.locked_paths, "locked_paths"))
        object.__setattr__(self, "locked_subtree_paths", _ids(self.locked_subtree_paths, "locked_subtree_paths"))
        if not isinstance(self.recovery, RecoveryPolicy):
            raise ValueError("recovery must be RecoveryPolicy")
        _stable(self.objective_version, "objective_version")

    def to_dict(self) -> dict[str, object]:
        return {
            "buildMode": "incremental",
            "rootItemId": self.root_item_id,
            "baseline": {"type": "default_preset", "presetId": self.preset_id},
            "constraints": self.constraints.to_dict(),
            "recoilWeightMilli": self.recoil_weight_milli,
            "lockedPaths": list(self.locked_paths),
            "lockedSubtreePaths": list(self.locked_subtree_paths),
            "removedPartRecovery": self.recovery.to_dict(),
            "objectiveVersion": self.objective_version,
        }


@dataclass(frozen=True, slots=True)
class SensitivityAnalysis:
    budget_enabled: bool = True
    budget_boundary_count: int = 6
    recoil_weight_enabled: bool = True
    log_min_tenths: int = LOG_MIN_TENTHS
    log_max_tenths: int = LOG_MAX_TENTHS
    log_step_tenths: int = 1
    ergonomics_boundary_milli: int = 5000

    def __post_init__(self) -> None:
        if not isinstance(self.budget_enabled, bool) or not isinstance(self.recoil_weight_enabled, bool):
            raise ValueError("sensitivity axis flags must be booleans")
        if not self.budget_enabled and not self.recoil_weight_enabled:
            raise ValueError("at least one sensitivity axis must be enabled")
        _integer(self.budget_boundary_count, "budget_boundary_count", 1, 20)
        if (self.log_min_tenths, self.log_max_tenths, self.log_step_tenths, self.ergonomics_boundary_milli) != (
            LOG_MIN_TENTHS,
            LOG_MAX_TENTHS,
            1,
            5000,
        ):
            raise ValueError("recoil-weight sensitivity grid is fixed at 201 positions")

    def to_dict(self) -> dict[str, object]:
        return {
            "budget": {"enabled": self.budget_enabled, "boundaryCount": self.budget_boundary_count},
            "recoilWeight": {
                "enabled": self.recoil_weight_enabled,
                "logMin": self.log_min_tenths / 10,
                "logMax": self.log_max_tenths / 10,
                "logStep": self.log_step_tenths / 10,
                "ergonomicsBoundary": self.ergonomics_boundary_milli / 1000,
            },
        }


@dataclass(frozen=True, slots=True)
class OptimizeRequest:
    snapshot: SnapshotSelector
    specification: OptimizeSpec
    output: OutputOptions = field(default_factory=OutputOptions)
    root_procurement_policy: RootProcurementPolicy = RootProcurementPolicy.INCLUDE

    def __post_init__(self) -> None:
        _request_parts(self.snapshot, self.output, SnapshotCapabilityProfile.OPTIMIZATION)
        if not isinstance(self.root_procurement_policy, RootProcurementPolicy):
            raise ValueError("root_procurement_policy must be a RootProcurementPolicy")

    def to_dict(self) -> dict[str, object]:
        operation = self.specification.to_dict()
        operation["rootProcurementPolicy"] = self.root_procurement_policy.value
        return _request_dict(self.snapshot, operation, self.output)


@dataclass(frozen=True, slots=True)
class PresetRequest:
    snapshot: SnapshotSelector
    specification: PresetSpec
    output: OutputOptions = field(default_factory=OutputOptions)

    def __post_init__(self) -> None:
        _request_parts(self.snapshot, self.output, SnapshotCapabilityProfile.OPTIMIZATION)

    def to_dict(self) -> dict[str, object]:
        return _request_dict(self.snapshot, self.specification.to_dict(), self.output)


@dataclass(frozen=True, slots=True)
class RepriceRequest:
    snapshot: SnapshotSelector
    source_result_id: str
    output: OutputOptions = field(default_factory=OutputOptions)

    def __post_init__(self) -> None:
        _request_parts(self.snapshot, self.output, SnapshotCapabilityProfile.OPTIMIZATION)
        _stable(self.source_result_id, "source_result_id")

    def to_dict(self) -> dict[str, object]:
        return _request_dict(self.snapshot, {"sourceResultId": self.source_result_id}, self.output)


@dataclass(frozen=True, slots=True)
class SubstituteRequest:
    snapshot: SnapshotSelector
    source_result_id: str
    target_path: str
    candidate_item_ids: tuple[str, ...] = ()
    output: OutputOptions = field(default_factory=OutputOptions)

    def __post_init__(self) -> None:
        _request_parts(self.snapshot, self.output, SnapshotCapabilityProfile.OPTIMIZATION)
        _stable(self.source_result_id, "source_result_id")
        _stable(self.target_path, "target_path")
        object.__setattr__(self, "candidate_item_ids", _ids(self.candidate_item_ids, "candidate_item_ids"))

    def to_dict(self) -> dict[str, object]:
        return _request_dict(
            self.snapshot,
            {
                "sourceResultId": self.source_result_id,
                "targetPath": self.target_path,
                "candidateItemIds": list(self.candidate_item_ids),
            },
            self.output,
        )


@dataclass(frozen=True, slots=True)
class SensitivityRequest:
    snapshot: SnapshotSelector
    specification: OptimizeSpec | PresetSpec
    analysis: SensitivityAnalysis = field(default_factory=SensitivityAnalysis)
    output: OutputOptions = field(default_factory=OutputOptions)

    def __post_init__(self) -> None:
        _request_parts(self.snapshot, self.output, SnapshotCapabilityProfile.OPTIMIZATION)
        if not isinstance(self.specification, (OptimizeSpec, PresetSpec)):
            raise ValueError("sensitivity specification must be OptimizeSpec or PresetSpec")
        if not isinstance(self.analysis, SensitivityAnalysis):
            raise ValueError("analysis must be SensitivityAnalysis")

    def to_dict(self) -> dict[str, object]:
        payload = self.specification.to_dict()
        payload["analysis"] = self.analysis.to_dict()
        return _request_dict(self.snapshot, payload, self.output)


@dataclass(frozen=True, slots=True)
class HeadRequest:
    snapshot: SnapshotSelector
    helmet_id: str
    selected_item_ids: tuple[str, ...] = ()
    output: OutputOptions = field(default_factory=OutputOptions)

    def __post_init__(self) -> None:
        _request_parts(self.snapshot, self.output, SnapshotCapabilityProfile.HEAD)
        _stable(self.helmet_id, "helmet_id")
        object.__setattr__(self, "selected_item_ids", _ids(self.selected_item_ids, "selected_item_ids"))

    def to_dict(self) -> dict[str, object]:
        return _request_dict(
            self.snapshot,
            {"helmetId": self.helmet_id, "selectedItemIds": list(self.selected_item_ids)},
            self.output,
        )


type LoadoutApplicationRequest = (
    OptimizeRequest | PresetRequest | RepriceRequest | SubstituteRequest | SensitivityRequest | HeadRequest
)


def request_command(request: LoadoutApplicationRequest) -> LoadoutCommand:
    if isinstance(request, OptimizeRequest):
        return LoadoutCommand.OPTIMIZE
    if isinstance(request, PresetRequest):
        return LoadoutCommand.PRESET
    if isinstance(request, RepriceRequest):
        return LoadoutCommand.REPRICE
    if isinstance(request, SubstituteRequest):
        return LoadoutCommand.SUBSTITUTE
    if isinstance(request, SensitivityRequest):
        return LoadoutCommand.SENSITIVITY
    if isinstance(request, HeadRequest):
        return LoadoutCommand.HEAD
    raise TypeError("unsupported Loadout application request")


def _request_parts(
    snapshot: object,
    output: object,
    required_capability: SnapshotCapabilityProfile,
) -> None:
    if not isinstance(snapshot, SnapshotSelector):
        raise ValueError("snapshot must be a SnapshotSelector")
    if snapshot.capability_profile is not required_capability:
        raise ValueError(f"request requires the {required_capability.value} snapshot capability")
    if not isinstance(output, OutputOptions):
        raise ValueError("output must be OutputOptions")


def _request_dict(
    snapshot: SnapshotSelector,
    operation: dict[str, object],
    output: OutputOptions,
) -> dict[str, object]:
    return {"snapshot": snapshot.as_dict(), "operation": operation, "output": output.to_dict()}


def _ids(values: object, field_name: str) -> tuple[str, ...]:
    if not isinstance(values, tuple):
        raise ValueError(f"{field_name} must be a tuple")
    normalized = tuple(sorted(_stable(value, field_name) for value in values))
    if len(set(normalized)) != len(normalized):
        raise ValueError(f"{field_name} must not contain duplicates")
    return normalized


def _stable(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field_name} must be a trimmed nonempty string")
    return value


def _integer(
    value: object,
    field_name: str,
    minimum: int,
    maximum: int = MAX_APPLICATION_INTEGER,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{field_name} is outside its supported integer range")
    return value


__all__ = [
    "AttributeConstraint",
    "ExportFormat",
    "ExportRequest",
    "FleaPriceBasis",
    "HeadRequest",
    "LoadoutApplicationRequest",
    "LoadoutCommand",
    "LoadoutConstraints",
    "OptimizeRequest",
    "OptimizeSpec",
    "OutputOptions",
    "PresetRequest",
    "PresetSpec",
    "RecoveryPolicy",
    "RepriceRequest",
    "RootProcurementPolicy",
    "SaveRequest",
    "SensitivityAnalysis",
    "SensitivityRequest",
    "SubstituteRequest",
    "request_command",
]
