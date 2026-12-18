from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import cast

import pytest

from tarkov_optimizer_cli.economy import EconomyGraph
from tarkov_optimizer_cli.economy_evidence import PublishedEconomyEvidence
from tarkov_optimizer_cli.economy_repository import ComputationContext, LoadedEconomy
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.loadout_catalog_repository import LoadedLoadoutCatalog
from tarkov_optimizer_cli.loadout_snapshot import (
    FrozenLoadoutSnapshotGateway,
    SnapshotCapabilityProfile,
    SnapshotSelector,
)
from tarkov_optimizer_cli.loadout_validation import LoadoutCatalogProjection, ProjectionCapability


def _context() -> ComputationContext:
    return ComputationContext(12, "pve", "catalog", "economy", None, "loadout-v1", (("disabledItemsRevision", 0),))


def _loaded() -> LoadedEconomy:
    return LoadedEconomy(EconomyGraph("pve"), _context(), None, "2026-01-01")


def _evidence() -> PublishedEconomyEvidence:
    return PublishedEconomyEvidence("economy", "catalog", "pve", "2026-01-01", (), (), ())


def _catalog(*, attributes_complete: bool = True) -> LoadedLoadoutCatalog:
    capabilities = tuple(
        ProjectionCapability(name, attributes_complete if name == "loadout_attributes" else True, "fixture")
        for name in (
            "category_conflicts",
            "item_conflicts",
            "loadout_attributes",
            "slot_conflicts",
            "slot_filters",
        )
    )
    return LoadedLoadoutCatalog(LoadoutCatalogProjection("catalog", (), (), capabilities), 0)


class _EconomyLoader:
    def __init__(self, loaded: LoadedEconomy) -> None:
        self.loaded = loaded
        self.calls: list[tuple[str, str | None, str | None, str]] = []

    def load_active(
        self,
        mode: str,
        *,
        profile_revision_id: str | None = None,
        profile_id: str | None = None,
        rules_version: str = "acquisition-v1",
        parameters: object = None,
    ) -> LoadedEconomy:
        del parameters
        self.calls.append((mode, profile_revision_id, profile_id, rules_version))
        return self.loaded


class _EvidenceLoader:
    def __init__(self, evidence: PublishedEconomyEvidence) -> None:
        self.evidence = evidence

    def load_active(self, mode: str, *, item_id: str | None = None) -> PublishedEconomyEvidence:
        del mode, item_id
        return self.evidence


class _CatalogLoader:
    def __init__(self, catalog: LoadedLoadoutCatalog) -> None:
        self.catalog = catalog
        self.contexts: list[ComputationContext] = []

    def load(self, context: ComputationContext, *, require_active: bool = True) -> LoadedLoadoutCatalog:
        assert require_active is True
        self.contexts.append(context)
        return self.catalog


def _gateway(
    *,
    loaded: LoadedEconomy | None = None,
    evidence: PublishedEconomyEvidence | None = None,
    catalog: LoadedLoadoutCatalog | None = None,
) -> tuple[FrozenLoadoutSnapshotGateway, _EconomyLoader, _CatalogLoader]:
    economy_loader = _EconomyLoader(loaded or _loaded())
    catalog_loader = _CatalogLoader(catalog or _catalog())
    gateway = FrozenLoadoutSnapshotGateway(
        economy_loader=economy_loader,
        evidence_loader=_EvidenceLoader(evidence or _evidence()),
        catalog_loader=catalog_loader,
    )
    return gateway, economy_loader, catalog_loader


def test_snapshot_binds_all_projections_to_one_context() -> None:
    gateway, economy_loader, catalog_loader = _gateway()

    snapshot = gateway.load(
        "pve",
        capability_profile=SnapshotCapabilityProfile.OPTIMIZATION,
        profile_revision_id="profile",
        rules_version="loadout-v2",
    )

    assert snapshot.context == _context()
    assert snapshot.economy.context is snapshot.context
    assert snapshot.catalog.projection.revision_id == snapshot.context.catalog_revision
    assert economy_loader.calls == [("pve", "profile", None, "loadout-v2")]
    assert catalog_loader.contexts == [snapshot.context]


def test_head_profile_does_not_require_attribute_completeness() -> None:
    gateway, _, _ = _gateway(catalog=_catalog(attributes_complete=False))

    snapshot = gateway.load("pve", capability_profile=SnapshotCapabilityProfile.HEAD)

    assert snapshot.capability_profile is SnapshotCapabilityProfile.HEAD


def test_optimization_fails_closed_when_attribute_capability_is_incomplete() -> None:
    gateway, _, _ = _gateway(catalog=_catalog(attributes_complete=False))

    with pytest.raises(AppError) as error:
        gateway.load("pve", capability_profile=SnapshotCapabilityProfile.OPTIMIZATION)

    assert error.value.code == "loadout_catalog_capability_missing"
    assert error.value.details["missingCapabilities"] == ("loadout_attributes",)


def test_evidence_scope_mismatch_fails_before_catalog_use() -> None:
    gateway, _, catalog_loader = _gateway(evidence=replace(_evidence(), generation_id="other"))

    with pytest.raises(AppError) as error:
        gateway.load("pve", capability_profile=SnapshotCapabilityProfile.HEAD)

    assert error.value.code == "economy_generation_mismatch"
    assert catalog_loader.contexts == []


def test_constructor_and_capability_profile_are_strict() -> None:
    with pytest.raises(ValueError, match="snapshot loaders"):
        FrozenLoadoutSnapshotGateway()
    gateway, _, _ = _gateway()
    with pytest.raises(AppError) as error:
        gateway.load("pve", capability_profile=cast(SnapshotCapabilityProfile, "head"))
    assert error.value.code == "loadout_capability_profile_invalid"


def test_selector_freeze_and_publish_freshness_check_use_the_same_scope() -> None:
    economy_loader = _EconomyLoader(_loaded())
    evidence_loader = _EvidenceLoader(_evidence())
    catalog_loader = _CatalogLoader(_catalog())
    gateway = FrozenLoadoutSnapshotGateway(
        economy_loader=economy_loader,
        evidence_loader=evidence_loader,
        catalog_loader=catalog_loader,
    )
    selector = SnapshotSelector(
        "pve",
        SnapshotCapabilityProfile.OPTIMIZATION,
        profile_revision_id="profile",
        parameters=(("priceMode", "smart"),),
    )

    snapshot = gateway.freeze(selector)
    gateway.assert_current(snapshot)

    assert snapshot.selector == selector
    assert economy_loader.calls == [
        ("pve", "profile", None, "loadout-v1"),
        ("pve", "profile", None, "loadout-v1"),
    ]
    assert all(context == snapshot.context for context in catalog_loader.contexts)


def test_publish_freshness_fails_closed_when_active_context_drifts() -> None:
    economy_loader = _EconomyLoader(_loaded())
    evidence_loader = _EvidenceLoader(_evidence())
    gateway = FrozenLoadoutSnapshotGateway(
        economy_loader=economy_loader,
        evidence_loader=evidence_loader,
        catalog_loader=_CatalogLoader(_catalog()),
    )
    snapshot = gateway.freeze(SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD))
    drifted_context = replace(_context(), economy_generation="economy-new")
    economy_loader.loaded = LoadedEconomy(EconomyGraph("pve"), drifted_context, None, "2026-01-02")
    evidence_loader.evidence = replace(_evidence(), generation_id="economy-new")

    with pytest.raises(AppError) as error:
        gateway.assert_current(snapshot)

    assert error.value.code == "loadout_snapshot_drift"
    assert error.value.exit_code == 5


@pytest.mark.parametrize(
    "factory",
    [
        lambda: SnapshotSelector("arena", SnapshotCapabilityProfile.HEAD),
        lambda: SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD, profile_id="p", profile_revision_id="r"),
        lambda: SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD, parameters=(("x", 1), ("x", 2))),
    ],
)
def test_snapshot_selector_rejects_invalid_or_ambiguous_scope(factory: Callable[[], object]) -> None:
    with pytest.raises(ValueError):
        factory()
