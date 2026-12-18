"""Production composition root for the six M3 Loadout commands."""

from __future__ import annotations

from dataclasses import dataclass

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.head_taxonomy_provider import RelationalHeadTaxonomyProvider
from tarkov_optimizer_cli.loadout_application import LoadoutApplicationService, OperationBinding
from tarkov_optimizer_cli.loadout_head_service import build_head_operation_binding
from tarkov_optimizer_cli.loadout_lifecycle_adapters import (
    IncrementalPresetAdapter,
    ProductionRepriceAdapter,
    ProductionSensitivityPointAdapter,
    ProductionSensitivityProjector,
    ProductionSensitivityReferenceAdapter,
    ProductionSensitivitySolverAdapter,
    ProductionSubstituteAdapter,
    UnroutedCanonicalizer,
    UnroutedModelBuilder,
    UnroutedRevalidator,
    UnroutedSolver,
    UnroutedValidator,
)
from tarkov_optimizer_cli.loadout_optimize_service import (
    build_optimize_operation_binding,
)
from tarkov_optimizer_cli.loadout_preset_repository import LoadoutPresetRepository
from tarkov_optimizer_cli.loadout_preset_service import LoadoutPresetService
from tarkov_optimizer_cli.loadout_repository import LoadoutResultRepository
from tarkov_optimizer_cli.loadout_reprice_service import LoadoutRepriceService
from tarkov_optimizer_cli.loadout_requests import LoadoutCommand
from tarkov_optimizer_cli.loadout_result_integration import (
    LoadoutResultDeliveryAdapter,
    SensitivityResultPersistenceAdapter,
)
from tarkov_optimizer_cli.loadout_sensitivity_service import (
    LoadoutSensitivityService,
    SensitivityEvidenceLedger,
    create_sensitivity_binding,
)
from tarkov_optimizer_cli.loadout_snapshot import FrozenLoadoutSnapshotGateway
from tarkov_optimizer_cli.loadout_solver_adapter import ProductionSolverAdapter
from tarkov_optimizer_cli.loadout_substitute_service import LoadoutSubstituteService
from tarkov_optimizer_cli.result_facade import LoadoutResultFacade


@dataclass(frozen=True, slots=True)
class LoadoutRuntime:
    """All public M3 services sharing one database-backed frozen-data boundary."""

    application: LoadoutApplicationService
    preset: LoadoutPresetService
    reprice: LoadoutRepriceService
    substitute: LoadoutSubstituteService
    sensitivity: LoadoutSensitivityService


def create_loadout_runtime(
    database: DatabaseManager, *, snapshots: FrozenLoadoutSnapshotGateway | None = None
) -> LoadoutRuntime:
    """Compose the production adapters without network access or startup writes."""

    snapshots = snapshots or FrozenLoadoutSnapshotGateway(database)
    facade = LoadoutResultFacade.from_database(database)
    delivery = LoadoutResultDeliveryAdapter(facade)
    solver = ProductionSolverAdapter()
    presets = LoadoutPresetRepository(database)
    incremental = IncrementalPresetAdapter(presets, solver)
    ledger = SensitivityEvidenceLedger()
    point = ProductionSensitivityPointAdapter(presets, incremental)
    sensitivity_binding = create_sensitivity_binding(
        ProductionSensitivityProjector(presets),
        ProductionSensitivitySolverAdapter(solver),
        point,
        point,
        ProductionSensitivityReferenceAdapter(presets, incremental, solver),
        ledger,
    )
    unused = unrouted_binding()
    application = LoadoutApplicationService(
        snapshots,
        {
            LoadoutCommand.HEAD: build_head_operation_binding(RelationalHeadTaxonomyProvider(database)),
            LoadoutCommand.OPTIMIZE: build_optimize_operation_binding(solver),
            LoadoutCommand.PRESET: unused,
            LoadoutCommand.REPRICE: unused,
            LoadoutCommand.SUBSTITUTE: unused,
            LoadoutCommand.SENSITIVITY: sensitivity_binding,
        },
        delivery,
    )
    reprice = ProductionRepriceAdapter()
    substitute = ProductionSubstituteAdapter()
    persistence = SensitivityResultPersistenceAdapter(LoadoutResultRepository(database), facade)
    return LoadoutRuntime(
        application,
        LoadoutPresetService(snapshots, incremental, incremental, delivery),
        LoadoutRepriceService(snapshots, facade, reprice, reprice),
        LoadoutSubstituteService(snapshots, facade, substitute, substitute),
        LoadoutSensitivityService(application, persistence, ledger),
    )


def unrouted_binding() -> OperationBinding:
    """Reject commands that an application host intentionally leaves unbound."""
    return OperationBinding(
        UnroutedValidator(),
        UnroutedModelBuilder(),
        UnroutedSolver(),
        UnroutedCanonicalizer(),
        UnroutedRevalidator(),
    )


__all__ = ["LoadoutRuntime", "create_loadout_runtime", "unrouted_binding"]
