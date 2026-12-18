"""Application binding for deterministic, signed-taxonomy head compatibility."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from tarkov_optimizer_cli.catalog_publisher import CatalogItemDTO, CatalogSlotDTO
from tarkov_optimizer_cli.head_taxonomy_provider import HeadTaxonomyProvider, VersionedHeadTaxonomy
from tarkov_optimizer_cli.loadout_application import OperationBinding
from tarkov_optimizer_cli.loadout_execution import MonotonicDeadline, ProgressSink, StopToken
from tarkov_optimizer_cli.loadout_head import HeadCompatibilityResult, evaluate_head_loadout
from tarkov_optimizer_cli.loadout_ports import (
    ApplicationDiagnostic,
    CanonicalResult,
    FrozenJsonObject,
    LoadoutPortError,
    OperationModel,
    PortErrorCategory,
    RevalidationOutcome,
    SolverOutcome,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_requests import HeadRequest, LoadoutApplicationRequest, LoadoutCommand
from tarkov_optimizer_cli.loadout_snapshot import FrozenLoadoutSnapshot, SnapshotCapabilityProfile
from tarkov_optimizer_cli.loadout_validation import LoadoutCatalogProjection


@dataclass(frozen=True, slots=True)
class HeadOperationModel(OperationModel):
    """Frozen head facts and their signed taxonomy identity."""

    items: tuple[CatalogItemDTO, ...]
    taxonomy: VersionedHeadTaxonomy

    def __post_init__(self) -> None:
        super(HeadOperationModel, self).__post_init__()
        if self.command is not LoadoutCommand.HEAD:
            raise ValueError("head operation model requires the head command")
        if not isinstance(self.items, tuple) or not all(isinstance(row, CatalogItemDTO) for row in self.items):
            raise ValueError("head items must be CatalogItemDTO values")
        if not isinstance(self.taxonomy, VersionedHeadTaxonomy):
            raise ValueError("head taxonomy must be versioned")
        if self.taxonomy.context_identity != self.context_identity:
            raise ValueError("head taxonomy must match the frozen context")


class HeadRequestValidator:
    """Reject persistence and any cross-capability request before snapshot work."""

    def validate(self, request: LoadoutApplicationRequest) -> None:
        if not isinstance(request, HeadRequest):
            raise LoadoutPortError(PortErrorCategory.VALIDATION, "loadout_head_request_required")
        if request.snapshot.capability_profile is not SnapshotCapabilityProfile.HEAD:
            raise LoadoutPortError(PortErrorCategory.VALIDATION, "loadout_head_capability_required")
        if request.output.requested:
            raise LoadoutPortError(PortErrorCategory.VALIDATION, "loadout_head_persistence_unsupported")


class HeadModelBuilder:
    """Bind the frozen Catalog projection to its independently signed taxonomy."""

    def __init__(self, taxonomy_provider: HeadTaxonomyProvider) -> None:
        self._taxonomy_provider = taxonomy_provider

    def build(
        self,
        request: LoadoutApplicationRequest,
        snapshot: FrozenLoadoutSnapshot,
    ) -> OperationModel:
        if not isinstance(request, HeadRequest):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_head_request_required")
        if snapshot.capability_profile is not SnapshotCapabilityProfile.HEAD:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_head_snapshot_mismatch")
        taxonomy = self._taxonomy_provider.load(snapshot.context)
        if (
            taxonomy.context_identity != snapshot.context_identity
            or taxonomy.catalog_revision != snapshot.catalog.projection.revision_id
        ):
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "head_taxonomy_context_mismatch")
        return HeadOperationModel(
            LoadoutCommand.HEAD,
            snapshot.context_identity,
            FrozenJsonObject.from_mapping(
                {
                    "operation": request.to_dict()["operation"],
                    "taxonomy": taxonomy.as_dict(),
                }
            ),
            _catalog_items(snapshot.catalog.projection),
            taxonomy,
        )


class HeadCompatibilitySolver:
    """Evaluate one deterministic head aggregate without pretending it is a weapon solve."""

    def solve(
        self,
        model: OperationModel,
        *,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress_sink: ProgressSink,
    ) -> SolverOutcome:
        del progress_sink
        if not isinstance(model, HeadOperationModel):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_head_model_required")
        if stop_token.is_stop_requested():
            return _terminal_outcome(SolverStatus.CANCELLED)
        if deadline.is_expired():
            return _terminal_outcome(SolverStatus.UNKNOWN)
        request = model.payload.to_dict()
        operation = request.get("operation")
        if not isinstance(operation, dict):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_head_operation_missing")
        helmet_id = operation.get("helmetId")
        selected = operation.get("selectedItemIds")
        if (
            not isinstance(helmet_id, str)
            or not isinstance(selected, list)
            or not all(isinstance(row, str) for row in selected)
        ):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_head_operation_invalid")
        result = evaluate_head_loadout(
            model.items,
            model.taxonomy.taxonomy,
            helmet_id=helmet_id,
            selected_item_ids=tuple(cast(list[str], selected)),
        )
        return SolverOutcome(
            SolverStatus.OPTIMAL,
            FrozenJsonObject.from_mapping(_head_payload(model.taxonomy, result)),
            None,
            True,
            True,
            True,
        )


class HeadCanonicalizer:
    def build(
        self,
        request: LoadoutApplicationRequest,
        snapshot: FrozenLoadoutSnapshot,
        outcome: SolverOutcome,
    ) -> CanonicalResult:
        del snapshot
        if not isinstance(request, HeadRequest) or outcome.payload is None:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_head_outcome_missing")
        return CanonicalResult("head-compatibility", outcome.payload)


class HeadRevalidator:
    """Re-evaluate from frozen Catalog facts and reload the signed taxonomy."""

    def __init__(self, taxonomy_provider: HeadTaxonomyProvider) -> None:
        self._taxonomy_provider = taxonomy_provider

    def revalidate(
        self,
        request: LoadoutApplicationRequest,
        snapshot: FrozenLoadoutSnapshot,
        result: CanonicalResult,
    ) -> RevalidationOutcome:
        if not isinstance(request, HeadRequest):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_head_request_required")
        taxonomy = self._taxonomy_provider.load(snapshot.context)
        expected = _head_payload(
            taxonomy,
            evaluate_head_loadout(
                _catalog_items(snapshot.catalog.projection),
                taxonomy.taxonomy,
                helmet_id=request.helmet_id,
                selected_item_ids=request.selected_item_ids,
            ),
        )
        valid = result.payload.to_dict() == expected
        diagnostics = () if valid else (ApplicationDiagnostic("head_revalidation_mismatch"),)
        return RevalidationOutcome(valid, snapshot.context_identity, diagnostics)


def build_head_operation_binding(taxonomy_provider: HeadTaxonomyProvider) -> OperationBinding:
    """Return the T20 head fragment consumed by the T23 composition root."""
    return OperationBinding(
        HeadRequestValidator(),
        HeadModelBuilder(taxonomy_provider),
        HeadCompatibilitySolver(),
        HeadCanonicalizer(),
        HeadRevalidator(taxonomy_provider),
    )


def _terminal_outcome(status: SolverStatus) -> SolverOutcome:
    return SolverOutcome(status, None, None, False, False, False)


def _catalog_items(catalog: LoadoutCatalogProjection) -> tuple[CatalogItemDTO, ...]:
    """Losslessly adapt the typed Loadout projection to the head domain DTO."""
    return tuple(
        CatalogItemDTO(
            item_id=row.item_id,
            width=1,
            height=1,
            stack_max_size=1,
            texts=(),
            category_ids=row.category_ids,
            slots=tuple(
                CatalogSlotDTO(slot.slot_id, slot.required, slot.allowed_item_ids, slot.excluded_item_ids)
                for slot in row.slots
            ),
            conflicting_item_ids=row.conflicting_item_ids,
            conflicting_category_ids=row.conflicting_category_ids,
            conflicting_slot_ids=row.conflicting_slot_ids,
            scaled_attributes=row.attributes.values,
        )
        for row in catalog.items
    )


def _head_payload(taxonomy: VersionedHeadTaxonomy, result: HeadCompatibilityResult) -> dict[str, object]:
    return {
        "compatible": result.compatible,
        "helmetId": result.helmet_id,
        "requestedItemIds": list(result.requested_item_ids),
        "resolvedItemIds": list(result.resolved_item_ids),
        "attachmentChain": [
            {
                "depth": row.depth,
                "parentItemId": row.parent_item_id,
                "slotId": row.slot_id,
                "itemId": row.item_id,
            }
            for row in result.attachment_chain
        ],
        "rejections": [
            {"code": row.code, "itemIds": list(row.item_ids), "slotId": row.slot_id} for row in result.rejections
        ],
        "taxonomy": taxonomy.as_dict(),
    }


__all__ = [
    "HeadCanonicalizer",
    "HeadCompatibilitySolver",
    "HeadModelBuilder",
    "HeadOperationModel",
    "HeadRequestValidator",
    "HeadRevalidator",
    "build_head_operation_binding",
]
