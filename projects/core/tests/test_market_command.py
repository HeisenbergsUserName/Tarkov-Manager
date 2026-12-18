from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.market_command import (
    dispatch_market_command,
    register_market_commands,
    render_market_result,
)
from tarkov_optimizer_cli.market_contracts import MarketAnalysis, MarketAnalysisKind
from tarkov_optimizer_cli.market_results import MarketDeliveryReceipt, MarketResultFacade
from tarkov_optimizer_cli.market_service import PriceGapRequest, RadarRequest
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(allow_abbrev=False)
    register_market_commands(parser.add_subparsers(dest="command", required=True))
    return parser


def _analysis(kind: str = "market_radar") -> MarketAnalysis:
    context = ComputationContext(
        SCHEMA_VERSION,
        "pve",
        "cat",
        "eco",
        None,
        "market-intelligence-v2",
        (("disabledItemsRevision", 0),),
    )
    return MarketAnalysis(
        cast(MarketAnalysisKind, kind),
        "complete",
        {"fixture": True},
        (context,),
        {"rows": [], "rowCount": 0},
    )


class _Service:
    def __init__(self) -> None:
        self.request: RadarRequest | PriceGapRequest | None = None

    def radar(self, request: RadarRequest) -> MarketAnalysis:
        self.request = request
        return _analysis()

    def price_gap(self, request: PriceGapRequest) -> MarketAnalysis:
        self.request = request
        return _analysis("market_price_gap")


@dataclass
class _Delivery:
    payload: dict[str, object]

    def to_dict(self) -> dict[str, object]:
        return self.payload


class _Facade:
    def __init__(self) -> None:
        self.call: tuple[object, ...] | None = None

    def deliver(
        self,
        analysis: MarketAnalysis,
        *,
        idempotency_key: str | None = None,
        exports: tuple[object, ...] = (),
    ) -> _Delivery:
        self.call = (analysis, idempotency_key, exports)
        return _Delivery({"save": {"resultId": analysis.identity}, "exports": []})


def test_radar_fragment_dispatches_explicit_selection_without_delivery_or_network() -> None:
    service = _Service()
    args = _parser().parse_args(
        [
            "market",
            "radar",
            "--mode",
            "pve",
            "--basis",
            "robust_history",
            "--history-days",
            "30",
            "--analysis-end-utc",
            "2026-10-05T00:00:00Z",
            "--query",
            " Alpha ",
            "--category",
            "armor",
            "--min-confidence",
            "high",
            "--sort",
            "confidence",
            "--profile-revision",
            "profile-rev",
        ]
    )

    payload = dispatch_market_command(args, service)  # type: ignore[arg-type]

    assert isinstance(service.request, RadarRequest)
    assert service.request.filters.query == "alpha"
    assert service.request.filters.category_ids == ("armor",)
    assert service.request.profile_revision_id == "profile-rev"
    assert payload["networkRequested"] is False
    assert payload["delivery"] == {"save": None, "exports": []}


@pytest.mark.parametrize(
    "args",
    [
        ["compare"],
        ["radar", "--mode", "pve", "--availability", "partial"],
        ["price-gap", "--mode", "pvp", "--highest-price-mode", "pve"],
    ],
)
def test_market_rejects_cross_mode_commands_and_filters(args: list[str]) -> None:
    with pytest.raises(SystemExit):
        _parser().parse_args(["market", *args])


def test_price_gap_fragment_delivers_only_when_explicitly_requested(tmp_path: Path) -> None:
    service = _Service()
    facade = _Facade()
    args = _parser().parse_args(
        [
            "market",
            "price-gap",
            "--mode",
            "pvp",
            "--view",
            "flea_to_trader",
            "--quantity",
            "5",
            "--save",
            "save-key",
            "--export-json",
            str(tmp_path / "market.json"),
        ]
    )

    payload = dispatch_market_command(
        args,
        service,  # type: ignore[arg-type]
        results=cast(MarketResultFacade, facade),
    )

    assert isinstance(service.request, PriceGapRequest)
    assert service.request.quantity == 5
    assert facade.call is not None and facade.call[1] == "save-key"
    assert payload["delivery"]["save"]["resultId"] == payload["analysisId"]  # type: ignore[index]


def test_invalid_domain_arguments_and_unwired_delivery_fail_closed(tmp_path: Path) -> None:
    service = _Service()
    quantity = _parser().parse_args(["market", "price-gap", "--mode", "pve", "--quantity", "0"])
    with pytest.raises(AppError) as invalid:
        dispatch_market_command(quantity, service)  # type: ignore[arg-type]
    assert invalid.value.code == "market_arguments_invalid"

    export = _parser().parse_args(["market", "radar", "--mode", "pve", "--export-markdown", str(tmp_path / "out.md")])
    with pytest.raises(AppError) as missing:
        dispatch_market_command(export, service)  # type: ignore[arg-type]
    assert missing.value.code == "market_arguments_invalid"


@pytest.mark.parametrize("cmd", ["radar", "price-gap"])
@pytest.mark.parametrize(
    "args", [["--min-profit", "1"], ["--min-profit-rate", "0.1"], ["--sort", "profit"], ["--sort", "profit_rate"]]
)
def test_market_rejects_retired_profit_controls(cmd: str, args: list[str]) -> None:
    with pytest.raises(SystemExit):
        _parser().parse_args(["market", cmd, "--mode", "pve", *args])


def test_rendering_is_deterministic_and_rejects_unknown_format() -> None:
    payload = _analysis().to_dict()
    payload["delivery"] = MarketDeliveryReceipt(None, ()).to_dict()

    human = render_market_result(payload, "human")
    encoded = render_market_result(payload, "json")

    assert "networkRequested: false" in human
    assert f"analysisId: {payload['analysisId']}" in human
    assert encoded.endswith("\n") and '"networkRequested": false' in encoded
    with pytest.raises(ValueError, match="human or json"):
        render_market_result(payload, "xml")
