from __future__ import annotations

from pathlib import Path
from typing import TypedDict

import pytest

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.profiles import ProfileService


class _ProfileArguments(TypedDict):
    display_name: str
    mode: str
    player_level: int
    flea_access: bool
    edition: str | None
    trader_levels: dict[str, int]
    incomplete_task_ids: list[str]


def _service(tmp_path: Path) -> ProfileService:
    manager = DatabaseManager(tmp_path / "profiles.sqlite3")
    manager.initialize()
    return ProfileService(manager)


def test_set_show_and_list_mode_isolated_immutable_revisions(tmp_path: Path) -> None:
    service = _service(tmp_path)
    pve_first = service.set_profile(
        "main",
        display_name="Main",
        mode="pve",
        player_level=30,
        flea_access=True,
        edition="standard",
        trader_levels={"prapor": 3},
        incomplete_task_ids=["task-b", "task-a"],
    )
    pvp = service.set_profile(
        "main",
        display_name="Main",
        mode="pvp",
        player_level=10,
        flea_access=False,
        edition=None,
        trader_levels={"prapor": 1},
    )
    pve_second = service.set_profile(
        "main",
        display_name="Main renamed",
        mode="pve",
        player_level=31,
        flea_access=True,
        edition="edge-of-darkness",
        trader_levels={"prapor": 3},
        incomplete_task_ids=["task-a"],
    )

    assert pve_first["revisionId"] != pve_second["revisionId"]
    assert service.show("main", mode="pve") == pve_second
    assert service.show("main", mode="pvp")["revisionId"] == pvp["revisionId"]
    assert service.show("main", mode="pve")["edition"] == "edge-of-darkness"
    listed = service.list_profiles()["profiles"]
    assert [(row["mode"], row["displayName"]) for row in listed] == [
        ("pve", "Main renamed"),
        ("pvp", "Main renamed"),
    ]
    assert service.database.status()["activeProfileRevisionCount"] == 2


def test_same_content_still_creates_new_revision_but_same_content_hash(tmp_path: Path) -> None:
    service = _service(tmp_path)
    kwargs: _ProfileArguments = {
        "display_name": "Main",
        "mode": "pvps",
        "player_level": 20,
        "flea_access": True,
        "edition": "standard",
        "trader_levels": {"therapist": 2},
        "incomplete_task_ids": ["task-a"],
    }
    first = service.set_profile("main", **kwargs)
    second = service.set_profile("main", **kwargs)
    assert first["revisionId"] != second["revisionId"]
    assert first["contentHash"] == second["contentHash"]


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"mode": "arena"}, "mode_invalid"),
        ({"player_level": True}, "integer_required"),
        ({"player_level": 0}, "integer_out_of_range"),
        ({"flea_access": 1}, "boolean_required"),
        ({"edition": "   "}, "stable_id_invalid"),
        ({"trader_levels": []}, "trader_levels_invalid"),
        ({"trader_levels": {"prapor": 0}}, "integer_out_of_range"),
        ({"incomplete_task_ids": "task-a"}, "task_ids_invalid"),
        ({"incomplete_task_ids": ["task-a", "task-a"]}, "task_duplicate"),
    ],
)
def test_validation(tmp_path: Path, overrides: dict[str, object], code: str) -> None:
    service = _service(tmp_path)
    arguments: dict[str, object] = {
        "display_name": "Main",
        "mode": "pve",
        "player_level": 20,
        "flea_access": True,
    }
    arguments.update(overrides)
    with pytest.raises(AppError) as caught:
        service.set_profile("main", **arguments)  # type: ignore[arg-type]
    assert caught.value.code == code


def test_show_missing_profile_and_empty_list(tmp_path: Path) -> None:
    service = _service(tmp_path)
    assert service.list_profiles() == {"profiles": []}
    with pytest.raises(AppError) as caught:
        service.show("missing", mode="pve")
    assert caught.value.code == "profile_unavailable"
