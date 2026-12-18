from __future__ import annotations

from decimal import Decimal

import pytest

from tarkov_optimizer_cli.loadout_sensitivity import (
    ProvenWeightResult,
    budget_points,
    display_weight,
    major_weight_boundaries,
    normalized_slider_index,
    recoil_weight_grid,
)


def test_default_and_custom_budget_points_follow_exact_integer_contract() -> None:
    assert budget_points() == (150_000, 200_000, 250_000, 300_000, 350_000, 400_000, 450_000)
    assert budget_points(100_001, boundary_count=2) == (65_000, 107_501, 150_002)


@pytest.mark.parametrize("value", [True, 0, 21])
def test_budget_boundary_count_fails_closed(value: object) -> None:
    with pytest.raises(ValueError):
        budget_points(boundary_count=value)  # type: ignore[arg-type]


def test_recoil_weight_grid_has_signed_endpoints_and_current_weight() -> None:
    grid = recoil_weight_grid()
    assert len(grid) == 201
    assert (grid[0].slider, grid[-1].slider) == (Decimal("-10"), Decimal("10"))
    assert grid[100].weight == Decimal(3)
    assert display_weight(grid[0].weight) == Decimal("0.90")
    assert display_weight(grid[-1].weight) == Decimal("10.00")
    assert normalized_slider_index("0.04") == 100
    assert normalized_slider_index("0.10") == 101
    assert normalized_slider_index("-0.10") == 99
    assert normalized_slider_index("-0.05") == 99
    assert normalized_slider_index("3.9") == 139
    for point in grid:
        assert normalized_slider_index(point.slider) == point.index
        assert float(point.weight) == pytest.approx(3 * (10 / 3) ** (float(point.slider) / 10), rel=1e-10)


def test_major_boundaries_keep_first_current_last_and_earliest_five_point_drop() -> None:
    results = tuple(
        ProvenWeightResult(index, Decimal(ergonomics), f"solution-{index}")
        for index, ergonomics in ((-50, 60), (-40, 58), (-30, 55), (0, 54), (20, 49), (50, 48))
    )
    selected = major_weight_boundaries(results, current_index=0)
    assert [value.index for value in selected] == [-50, -30, 0, 20, 50]
    with pytest.raises(ValueError):
        major_weight_boundaries(
            (*results[:-1], ProvenWeightResult(50, Decimal(48), "x", optimal=False)), current_index=0
        )
