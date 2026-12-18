from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_cache import EconomyRouteCacheRepository, RouteCacheKey
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import AppError


class _Clock:
    def __init__(self) -> None:
        self.tick = 0

    def __call__(self) -> str:
        self.tick += 1
        return f"2026-09-28T00:00:{self.tick:02d}+00:00"


def _manager(tmp_path: Path) -> DatabaseManager:
    manager = DatabaseManager(tmp_path / "cache.sqlite3")
    manager.initialize()
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO catalog_revisions("
            "revision_id, migration_legacy_hash, content_sha256, numeric_content_sha256, "
            "m2_eligible, source_label, created_at, active"
            ") VALUES ('cat-1', 'legacy-1', 'content-1', 'numeric-1', 1, 'fixture', 'now', 1)"
        )
        for item_id in ("item-a", "item-b", "item-c"):
            connection.execute(
                "INSERT INTO catalog_items("
                "revision_id, item_id, content_sha256, source_path, raw_json, width, height, stack_max_size"
                ") VALUES ('cat-1', ?, 'hash', 'fixture', '{}', 1, 1, 1)",
                (item_id,),
            )
        connection.execute(
            "INSERT INTO economy_generations("
            "generation_id, catalog_revision_id, mode, content_sha256, source_fetched_at, "
            "source_label, published_at, active"
            ") VALUES ('eco-1', 'cat-1', 'pve', 'hash-1', '2026-09-28T00:00:00Z', 'fixture', 'now', 1)"
        )
        connection.commit()
    return manager


def _key(*, item_id: str = "item-a", parameters: tuple[tuple[str, str | int | bool | None], ...] = ()) -> RouteCacheKey:
    return RouteCacheKey(
        ComputationContext(4, "pve", "cat-1", "eco-1", None, "route-v1", parameters),
        item_id,
        2,
        "mixed",
        "player",
        3,
    )


def test_put_and_get_preserve_canonical_frozen_result(tmp_path: Path) -> None:
    repository = EconomyRouteCacheRepository(_manager(tmp_path), clock=_Clock())
    key = _key(parameters=(("maxAlternatives", 8),))

    stored = repository.put(key, {"best": {"costRUB": 42}, "alternatives": []})
    loaded = repository.get(key)

    assert loaded is not None
    assert loaded.cache_key == key.identity
    assert loaded.result == {"alternatives": [], "best": {"costRUB": 42}}
    assert loaded.result_sha256 == stored.result_sha256
    assert loaded.created_at == stored.created_at
    assert loaded.accessed_at != stored.accessed_at


@pytest.mark.parametrize(
    "changed",
    [
        lambda key: replace(key, context=replace(key.context, schema_version=3)),
        lambda key: replace(key, context=replace(key.context, mode="pvp")),
        lambda key: replace(key, context=replace(key.context, catalog_revision="cat-2")),
        lambda key: replace(key, context=replace(key.context, economy_generation="eco-2")),
        lambda key: replace(key, context=replace(key.context, profile_revision="profile-2")),
        lambda key: replace(key, context=replace(key.context, rules_version="route-v2")),
        lambda key: replace(key, context=replace(key.context, parameters=(("frontier", 64),))),
        lambda key: replace(key, item_id="item-b"),
        lambda key: replace(key, quantity=3),
        lambda key: replace(key, source_policy="trader"),
        lambda key: replace(key, availability_mode="ignore_unlocks"),
        lambda key: replace(key, max_depth=2),
    ],
    ids=[
        "schema",
        "mode",
        "catalog",
        "economy",
        "profile",
        "rules",
        "parameters",
        "item",
        "quantity",
        "source-policy",
        "availability",
        "max-depth",
    ],
)
def test_every_numeric_identity_change_is_a_cache_miss(tmp_path: Path, changed: object) -> None:
    repository = EconomyRouteCacheRepository(_manager(tmp_path), clock=_Clock())
    original = _key()
    repository.put(original, {"costRUB": 10})

    alternate = changed(original)  # type: ignore[operator]

    assert alternate.identity != original.identity
    assert repository.get(alternate) is None


def test_locale_and_terminal_format_cannot_change_cache_identity(tmp_path: Path) -> None:
    repository = EconomyRouteCacheRepository(_manager(tmp_path), clock=_Clock())
    key = _key()
    repository.put(key, {"itemId": "item-a", "costRUB": 10})

    identities_by_presentation = {
        (locale, terminal_format): key.identity for locale in ("en", "zh-CN") for terminal_format in ("human", "json")
    }

    assert len(set(identities_by_presentation.values())) == 1
    assert repository.get(key) is not None


def test_deterministic_lru_evicts_least_recently_accessed(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    repository = EconomyRouteCacheRepository(manager, max_entries=2, clock=_Clock())
    key_a = _key(item_id="item-a")
    key_b = _key(item_id="item-b")
    key_c = _key(item_id="item-c")
    repository.put(key_a, {"costRUB": 1})
    repository.put(key_b, {"costRUB": 2})
    assert repository.get(key_a) is not None

    repository.put(key_c, {"costRUB": 3})

    assert repository.get(key_a) is not None
    assert repository.get(key_b) is None
    assert repository.get(key_c) is not None


def test_corrupt_payload_fails_closed_and_is_removed(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    repository = EconomyRouteCacheRepository(manager, clock=_Clock())
    key = _key()
    repository.put(key, {"costRUB": 10})
    with sqlite3.connect(manager.path) as connection:
        connection.execute(
            "UPDATE economy_routes SET result_sha256 = ? WHERE cache_key = ?",
            ("0" * 64, key.identity),
        )

    assert repository.get(key) is None
    with sqlite3.connect(manager.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM economy_routes").fetchone() == (0,)


def test_put_replaces_a_corrupt_existing_row(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    repository = EconomyRouteCacheRepository(manager, clock=_Clock())
    key = _key()
    repository.put(key, {"costRUB": 10})
    with sqlite3.connect(manager.path) as connection:
        connection.execute(
            "UPDATE economy_routes SET result_sha256 = ? WHERE cache_key = ?",
            ("0" * 64, key.identity),
        )

    replaced = repository.put(key, {"costRUB": 11})

    assert replaced.result == {"costRUB": 11}
    assert repository.get(key) is not None


@pytest.mark.parametrize(
    ("column", "value", "ignore_checks"),
    [
        ("rules_version", "changed-after-keying", False),
        ("result_json", sqlite3.Binary(b"{}"), False),
        ("result_json", "{", True),
        ("result_json", "[]", True),
        ("result_json", '{ "costRUB": 10 }', False),
        ("created_at", "", False),
        ("accessed_at", "", False),
    ],
    ids=[
        "identity-column-mismatch",
        "non-text-json",
        "invalid-json",
        "non-object-json",
        "noncanonical-json",
        "empty-created-at",
        "empty-accessed-at",
    ],
)
def test_sql_corruption_never_returns_a_cached_result(
    tmp_path: Path,
    column: str,
    value: object,
    ignore_checks: bool,
) -> None:
    manager = _manager(tmp_path)
    repository = EconomyRouteCacheRepository(manager, clock=_Clock())
    key = _key()
    repository.put(key, {"costRUB": 10})
    with sqlite3.connect(manager.path) as connection:
        if ignore_checks:
            connection.execute("PRAGMA ignore_check_constraints=ON")
        connection.execute(f"UPDATE economy_routes SET {column} = ? WHERE cache_key = ?", (value, key.identity))

    assert repository.get(key) is None
    with sqlite3.connect(manager.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM economy_routes").fetchone() == (0,)


def test_get_rolls_back_when_access_timestamp_cannot_be_written(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    repository = EconomyRouteCacheRepository(manager, clock=_Clock())
    key = _key()
    stored = repository.put(key, {"costRUB": 10})
    with sqlite3.connect(manager.path) as connection:
        connection.execute(
            "CREATE TRIGGER reject_route_cache_touch BEFORE UPDATE OF accessed_at ON economy_routes "
            "BEGIN SELECT RAISE(ABORT, 'touch rejected'); END"
        )

    with pytest.raises(sqlite3.IntegrityError, match="touch rejected"):
        repository.get(key)

    with sqlite3.connect(manager.path) as connection:
        assert connection.execute(
            "SELECT accessed_at FROM economy_routes WHERE cache_key = ?", (key.identity,)
        ).fetchone() == (stored.accessed_at,)


def test_old_generation_cache_is_explicitly_readable_but_not_active(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    repository = EconomyRouteCacheRepository(manager, clock=_Clock())
    old_key = _key()
    repository.put(old_key, {"costRUB": 10})
    with manager.write_session() as connection:
        connection.execute("UPDATE economy_generations SET active = 0 WHERE generation_id = 'eco-1'")
        connection.execute(
            "INSERT INTO economy_generations("
            "generation_id, catalog_revision_id, mode, content_sha256, source_fetched_at, "
            "source_label, published_at, active"
            ") VALUES ('eco-2', 'cat-1', 'pve', 'hash-2', '2026-09-28T01:00:00Z', 'fixture', 'later', 1)"
        )
        connection.commit()

    assert repository.get(old_key) is not None
    assert repository.get_active(old_key) is None
    assert repository.get(replace(old_key, context=replace(old_key.context, economy_generation="eco-2"))) is None


def test_same_identity_cannot_overwrite_a_frozen_result(tmp_path: Path) -> None:
    repository = EconomyRouteCacheRepository(_manager(tmp_path), clock=_Clock())
    key = _key()
    repository.put(key, {"costRUB": 10})

    with pytest.raises(AppError) as caught:
        repository.put(key, {"costRUB": 11})

    assert caught.value.code == "route_cache_conflict"
    loaded = repository.get(key)
    assert loaded is not None and loaded.result == {"costRUB": 10}


def test_idempotent_put_keeps_original_creation_time(tmp_path: Path) -> None:
    repository = EconomyRouteCacheRepository(_manager(tmp_path), clock=_Clock())
    key = _key()
    first = repository.put(key, {"costRUB": 10})
    second = repository.put(key, {"costRUB": 10})

    assert second.created_at == first.created_at
    assert second.accessed_at != first.accessed_at


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("quantity", 0, "route_cache_integer_invalid"),
        ("source_policy", "automatic", "source_policy_invalid"),
        ("availability_mode", "unknown", "availability_mode_invalid"),
        ("max_depth", 4, "route_cache_integer_invalid"),
    ],
)
def test_invalid_cache_identity_is_rejected(field: str, value: object, code: str) -> None:
    values = {
        "context": ComputationContext(4, "pve", "cat-1", "eco-1", None, "route-v1", ()),
        "item_id": "item-a",
        "quantity": 1,
        "source_policy": "mixed",
        "availability_mode": "player",
        "max_depth": 3,
    }
    values[field] = value
    with pytest.raises(AppError) as caught:
        RouteCacheKey(**values)  # type: ignore[arg-type]
    assert caught.value.code == code


@pytest.mark.parametrize("value", [object(), float("nan")], ids=["non-json-type", "nan"])
def test_noncanonical_json_result_is_rejected(tmp_path: Path, value: object) -> None:
    repository = EconomyRouteCacheRepository(_manager(tmp_path), clock=_Clock())

    with pytest.raises(AppError) as caught:
        repository.put(_key(), {"invalid": value})

    assert caught.value.code == "route_cache_json_invalid"


@pytest.mark.parametrize("item_id", ["", " item-a", 42], ids=["empty", "untrimmed", "non-string"])
def test_item_identity_must_be_trimmed_text(item_id: object) -> None:
    with pytest.raises(AppError) as caught:
        RouteCacheKey(
            ComputationContext(4, "pve", "cat-1", "eco-1", None, "route-v1", ()),
            item_id,  # type: ignore[arg-type]
            1,
            "mixed",
            "player",
            3,
        )

    assert caught.value.code == "route_cache_identity_invalid"


@pytest.mark.parametrize("max_entries", [True, 0, 1_000_001], ids=["bool", "zero", "too-large"])
def test_cache_size_must_be_a_bounded_integer(tmp_path: Path, max_entries: object) -> None:
    with pytest.raises(AppError) as caught:
        EconomyRouteCacheRepository(_manager(tmp_path), max_entries=max_entries)  # type: ignore[arg-type]

    assert caught.value.code == "route_cache_integer_invalid"


def test_clock_must_return_trimmed_nonempty_text(tmp_path: Path) -> None:
    repository = EconomyRouteCacheRepository(_manager(tmp_path), clock=lambda: " now ")

    with pytest.raises(AppError) as caught:
        repository.get(_key())

    assert caught.value.code == "route_cache_identity_invalid"
