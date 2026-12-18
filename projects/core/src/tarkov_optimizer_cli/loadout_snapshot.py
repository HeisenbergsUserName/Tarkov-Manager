"""Production snapshot boundary for Loadout application use cases."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Protocol

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_evidence import EconomyEvidenceRepository, PublishedEconomyEvidence
from tarkov_optimizer_cli.economy_repository import (
    ComputationContext,
    ContextScalar,
    EconomyRepository,
    LoadedEconomy,
)
from tarkov_optimizer_cli.errors import EXIT_CONFLICT, AppError, data_error
from tarkov_optimizer_cli.loadout_catalog_repository import LoadedLoadoutCatalog, LoadoutCatalogRepository
from tarkov_optimizer_cli.loadout_economy import LoadoutEconomyProjection
from tarkov_optimizer_cli.settings import SettingsService


class SnapshotCapabilityProfile(StrEnum):
    HEAD = "head"
    OPTIMIZATION = "optimization"


@dataclass(frozen=True, slots=True)
class SnapshotSelector:
    """Immutable selector for one mode-scoped computation snapshot."""

    mode: str
    capability_profile: SnapshotCapabilityProfile
    profile_revision_id: str | None = None
    profile_id: str | None = None
    rules_version: str = "loadout-v1"
    parameters: tuple[tuple[str, ContextScalar], ...] = ()

    def __post_init__(self) -> None:
        if self.mode not in {"pve", "pvp", "pvps"}:
            raise ValueError("mode must be pve, pvp, or pvps")
        if not isinstance(self.capability_profile, SnapshotCapabilityProfile):
            raise ValueError("capability_profile must be a SnapshotCapabilityProfile")
        if self.profile_revision_id is not None and self.profile_id is not None:
            raise ValueError("profile_revision_id and profile_id are mutually exclusive")
        for field_name, value in (
            ("profile_revision_id", self.profile_revision_id),
            ("profile_id", self.profile_id),
            ("rules_version", self.rules_version),
        ):
            if value is not None and (not isinstance(value, str) or not value.strip() or value != value.strip()):
                raise ValueError(f"{field_name} must be a trimmed nonempty string")
        normalized = tuple(sorted(self.parameters, key=lambda row: row[0]))
        if len({key for key, _ in normalized}) != len(normalized):
            raise ValueError("snapshot parameter names must be unique")
        for key, parameter_value in normalized:
            if not isinstance(key, str) or not key.strip() or key != key.strip():
                raise ValueError("snapshot parameter names must be trimmed nonempty strings")
            if not isinstance(parameter_value, (str, int, bool, type(None))):
                raise ValueError("snapshot parameter values must be JSON scalar values")
        object.__setattr__(self, "parameters", normalized)

    def as_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "capabilityProfile": self.capability_profile.value,
            "profileRevisionId": self.profile_revision_id,
            "profileId": self.profile_id,
            "rulesVersion": self.rules_version,
            "parameters": dict(self.parameters),
        }


_REQUIRED_CAPABILITIES: dict[SnapshotCapabilityProfile, frozenset[str]] = {
    SnapshotCapabilityProfile.HEAD: frozenset(
        {"category_conflicts", "item_conflicts", "slot_conflicts", "slot_filters"}
    ),
    SnapshotCapabilityProfile.OPTIMIZATION: frozenset(
        {"category_conflicts", "item_conflicts", "loadout_attributes", "slot_conflicts", "slot_filters"}
    ),
}


class _EconomyLoader(Protocol):
    def load_active(
        self,
        mode: str,
        *,
        profile_revision_id: str | None = None,
        profile_id: str | None = None,
        rules_version: str = "acquisition-v1",
        parameters: Mapping[str, ContextScalar] | None = None,
    ) -> LoadedEconomy: ...


class _EvidenceLoader(Protocol):
    def load_active(self, mode: str, *, item_id: str | None = None) -> PublishedEconomyEvidence: ...


class _CatalogLoader(Protocol):
    def load(self, context: ComputationContext, *, require_active: bool = True) -> LoadedLoadoutCatalog: ...


@dataclass(frozen=True, slots=True)
class FrozenLoadoutSnapshot:
    context: ComputationContext
    catalog: LoadedLoadoutCatalog
    economy: LoadoutEconomyProjection
    source_fetched_at: str
    capability_profile: SnapshotCapabilityProfile
    selector: SnapshotSelector | None = None

    @property
    def context_identity(self) -> str:
        return self.context.identity


class FrozenLoadoutSnapshotGateway:
    """Bind all production read models to one fail-closed computation context."""

    def __init__(
        self,
        database: DatabaseManager | None = None,
        *,
        economy_loader: _EconomyLoader | None = None,
        evidence_loader: _EvidenceLoader | None = None,
        catalog_loader: _CatalogLoader | None = None,
    ) -> None:
        if database is None and (economy_loader is None or evidence_loader is None or catalog_loader is None):
            raise ValueError("database or all snapshot loaders are required")
        self._settings = SettingsService(database) if database is not None else None
        self._economy = economy_loader or EconomyRepository(_required_database(database))
        self._evidence = evidence_loader or EconomyEvidenceRepository(_required_database(database))
        self._catalog = catalog_loader or LoadoutCatalogRepository(_required_database(database))

    def load(
        self,
        mode: str,
        *,
        capability_profile: SnapshotCapabilityProfile,
        profile_revision_id: str | None = None,
        profile_id: str | None = None,
        rules_version: str = "loadout-v1",
        parameters: Mapping[str, ContextScalar] | None = None,
    ) -> FrozenLoadoutSnapshot:
        if not isinstance(capability_profile, SnapshotCapabilityProfile):
            raise data_error("loadout_capability_profile_invalid", "Loadout snapshot capability profile 无效。")
        frozen_parameters = dict(parameters or {})
        frozen_parameters.pop("loadoutDisabledRevision", None)
        blocked: set[str] = set()
        if self._settings and capability_profile is SnapshotCapabilityProfile.OPTIMIZATION:
            setting = self._settings.get_disabled_item_ids(loadout_only=True)
            blocked.update(setting["disabledItemIds"])
            frozen_parameters["loadoutDisabledRevision"] = setting["revision"]
        loaded = self._economy.load_active(
            mode,
            profile_revision_id=profile_revision_id,
            profile_id=profile_id,
            rules_version=rules_version,
            parameters=frozen_parameters,
        )
        evidence = self._evidence.load_active(mode)
        economy = LoadoutEconomyProjection.from_loaded(loaded, evidence)
        catalog = self._catalog.load(loaded.context, require_active=True)
        if blocked:
            blocked.update(catalog.projection.disabled_item_ids)
            projection = replace(catalog.projection, disabled_item_ids=tuple(sorted(blocked)))
            catalog = replace(catalog, projection=projection)
        _require_capabilities(catalog, capability_profile)
        selector = SnapshotSelector(
            mode,
            capability_profile,
            profile_revision_id,
            profile_id,
            rules_version,
            tuple((parameters or {}).items()),
        )
        return FrozenLoadoutSnapshot(
            loaded.context,
            catalog,
            economy,
            loaded.source_fetched_at,
            capability_profile,
            selector,
        )

    def freeze(self, selector: SnapshotSelector) -> FrozenLoadoutSnapshot:
        if not isinstance(selector, SnapshotSelector):
            raise data_error("loadout_snapshot_selector_invalid", "Loadout snapshot selector 无效。")
        return self.load(
            selector.mode,
            capability_profile=selector.capability_profile,
            profile_revision_id=selector.profile_revision_id,
            profile_id=selector.profile_id,
            rules_version=selector.rules_version,
            parameters=dict(selector.parameters),
        )

    def assert_current(self, snapshot: FrozenLoadoutSnapshot) -> None:
        """Fail closed if active pointers changed after the snapshot was frozen."""
        if snapshot.selector is None:
            raise data_error("loadout_snapshot_selector_missing", "冻结快照缺少可重验的 selector。")
        current = self.freeze(snapshot.selector)
        if current.context_identity != snapshot.context_identity:
            raise AppError(
                "loadout_snapshot_drift",
                "Loadout 计算期间 active context 已改变。",
                EXIT_CONFLICT,
                {
                    "frozenContextIdentity": snapshot.context_identity,
                    "currentContextIdentity": current.context_identity,
                },
            )


def _require_capabilities(catalog: LoadedLoadoutCatalog, profile: SnapshotCapabilityProfile) -> None:
    required = _REQUIRED_CAPABILITIES[profile]
    capability_map = {capability.capability: capability for capability in catalog.projection.capabilities}
    missing = tuple(
        sorted(
            capability
            for capability in required
            if capability not in capability_map or not capability_map[capability].complete
        )
    )
    if missing:
        raise data_error(
            "loadout_catalog_capability_missing",
            "当前 Catalog revision 缺少该 Loadout 用例所需的完整事实。",
            missingCapabilities=missing,
        )


def _required_database(database: DatabaseManager | None) -> DatabaseManager:
    if database is None:  # pragma: no cover - guarded by constructor validation
        raise RuntimeError("database is required")
    return database


__all__ = [
    "FrozenLoadoutSnapshot",
    "FrozenLoadoutSnapshotGateway",
    "SnapshotCapabilityProfile",
    "SnapshotSelector",
]
