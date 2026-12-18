"""T40-ready Market-owned schema fragment.

This module intentionally does not edit or register with the central migration
registry.  T40 assigns the global migration number and calls the SQL fragment.
``install_market_schema_for_test`` exists only for isolated module acceptance.
"""

from __future__ import annotations

import sqlite3

MARKET_SCHEMA_FRAGMENT_VERSION = 1

MARKET_SCHEMA_SQL = """
CREATE TABLE market_analyses (
    result_id TEXT PRIMARY KEY CHECK (length(result_id) = 64),
    analysis_kind TEXT NOT NULL
        CHECK (analysis_kind IN ('market_radar','market_price_gap')),
    analysis_schema_version INTEGER NOT NULL CHECK (analysis_schema_version >= 1),
    analysis_id TEXT NOT NULL UNIQUE CHECK (length(analysis_id) = 64),
    idempotency_key TEXT NOT NULL UNIQUE CHECK (length(trim(idempotency_key)) > 0),
    request_json TEXT NOT NULL CHECK (json_valid(request_json) AND json_type(request_json) = 'object'),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json) AND json_type(payload_json) = 'object'),
    payload_sha256 TEXT NOT NULL CHECK (length(payload_sha256) = 64),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0)
);

CREATE TABLE market_analysis_contexts (
    result_id TEXT NOT NULL REFERENCES market_analyses(result_id) ON DELETE RESTRICT,
    ordinal INTEGER NOT NULL CHECK (ordinal = 0),
    mode TEXT NOT NULL CHECK (mode IN ('pve','pvp','pvps')),
    catalog_revision_id TEXT NOT NULL REFERENCES catalog_revisions(revision_id),
    economy_generation_id TEXT NOT NULL REFERENCES economy_generations(generation_id),
    profile_revision_id TEXT REFERENCES profile_revisions(revision_id),
    context_identity TEXT NOT NULL CHECK (length(context_identity) = 64),
    PRIMARY KEY (result_id, ordinal),
    UNIQUE (result_id, mode)
);
CREATE INDEX market_analysis_kind_created ON market_analyses(analysis_kind, created_at, result_id);

CREATE TABLE market_filter_presets (
    preset_id TEXT PRIMARY KEY CHECK (length(preset_id) = 64),
    preset_name TEXT NOT NULL CHECK (length(trim(preset_name)) > 0),
    preset_version INTEGER NOT NULL CHECK (preset_version >= 1),
    filter_json TEXT NOT NULL CHECK (json_valid(filter_json) AND json_type(filter_json) = 'object'),
    filter_sha256 TEXT NOT NULL CHECK (length(filter_sha256) = 64),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    UNIQUE (preset_name, preset_version)
);

CREATE TABLE market_history_aggregates (
    aggregate_id TEXT PRIMARY KEY CHECK (length(aggregate_id) = 64),
    mode TEXT NOT NULL CHECK (mode IN ('pve','pvp','pvps')),
    catalog_revision_id TEXT NOT NULL,
    economy_generation_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    analysis_start_utc TEXT NOT NULL,
    analysis_end_utc TEXT NOT NULL,
    bucket_seconds INTEGER NOT NULL CHECK (bucket_seconds = 7200),
    aggregate_json TEXT NOT NULL CHECK (json_valid(aggregate_json) AND json_type(aggregate_json) = 'object'),
    aggregate_sha256 TEXT NOT NULL CHECK (length(aggregate_sha256) = 64),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
    FOREIGN KEY (economy_generation_id, mode, catalog_revision_id)
        REFERENCES economy_generations(generation_id, mode, catalog_revision_id),
    FOREIGN KEY (catalog_revision_id, item_id)
        REFERENCES catalog_items(revision_id, item_id)
);
CREATE INDEX market_history_lookup
    ON market_history_aggregates(mode, item_id, analysis_end_utc, economy_generation_id);

CREATE TRIGGER market_analyses_no_update
BEFORE UPDATE ON market_analyses BEGIN
    SELECT RAISE(ABORT, 'market analyses are immutable');
END;
CREATE TRIGGER market_analyses_no_delete
BEFORE DELETE ON market_analyses BEGIN
    SELECT RAISE(ABORT, 'market analyses are immutable');
END;
CREATE TRIGGER market_analysis_contexts_no_update
BEFORE UPDATE ON market_analysis_contexts BEGIN
    SELECT RAISE(ABORT, 'market analysis contexts are immutable');
END;
CREATE TRIGGER market_analysis_contexts_no_delete
BEFORE DELETE ON market_analysis_contexts BEGIN
    SELECT RAISE(ABORT, 'market analysis contexts are immutable');
END;
CREATE TRIGGER market_filter_presets_no_update
BEFORE UPDATE ON market_filter_presets BEGIN
    SELECT RAISE(ABORT, 'market filter presets are versioned and immutable');
END;
CREATE TRIGGER market_filter_presets_no_delete
BEFORE DELETE ON market_filter_presets BEGIN
    SELECT RAISE(ABORT, 'market filter presets are versioned and immutable');
END;
CREATE TRIGGER market_history_aggregates_no_update
BEFORE UPDATE ON market_history_aggregates BEGIN
    SELECT RAISE(ABORT, 'market history aggregates are immutable');
END;
CREATE TRIGGER market_history_aggregates_no_delete
BEFORE DELETE ON market_history_aggregates BEGIN
    SELECT RAISE(ABORT, 'market history aggregates are immutable');
END;
"""


def install_market_schema_for_test(connection: sqlite3.Connection) -> None:
    """Install the unnumbered fragment without changing ``PRAGMA user_version``."""
    if not isinstance(connection, sqlite3.Connection):
        raise TypeError("connection must be sqlite3.Connection")
    connection.executescript(MARKET_SCHEMA_SQL)


__all__ = ["MARKET_SCHEMA_FRAGMENT_VERSION", "MARKET_SCHEMA_SQL", "install_market_schema_for_test"]
