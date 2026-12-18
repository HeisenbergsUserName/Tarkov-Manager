"""Versioned SQLite schema owned by the clean-room CLI project."""

from __future__ import annotations

from tarkov_optimizer_cli.market_schema import MARKET_SCHEMA_SQL

SCHEMA_VERSION = 17
MINIMUM_RESTORE_SCHEMA = 1

MIGRATION_001 = """
CREATE TABLE IF NOT EXISTS platform_schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS platform_import_runs (
    run_id TEXT PRIMARY KEY,
    manifest_hash TEXT NOT NULL UNIQUE,
    source_label TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('succeeded')),
    item_count INTEGER NOT NULL CHECK (item_count >= 0),
    disabled_count INTEGER NOT NULL CHECK (disabled_count >= 0),
    applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS platform_import_files (
    run_id TEXT NOT NULL REFERENCES platform_import_runs(run_id) ON DELETE CASCADE,
    relative_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    domain TEXT NOT NULL,
    disposition TEXT NOT NULL,
    PRIMARY KEY (run_id, relative_path)
);
CREATE TABLE IF NOT EXISTS platform_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS platform_results (
    result_id TEXT PRIMARY KEY,
    module TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    parent_result_id TEXT REFERENCES platform_results(result_id),
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS platform_artifacts (
    artifact_id TEXT PRIMARY KEY,
    result_id TEXT NOT NULL REFERENCES platform_results(result_id),
    format TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS catalog_revisions (
    revision_id TEXT PRIMARY KEY,
    manifest_hash TEXT NOT NULL UNIQUE,
    source_label TEXT NOT NULL,
    created_at TEXT NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0, 1))
);
CREATE UNIQUE INDEX IF NOT EXISTS catalog_one_active_revision ON catalog_revisions(active) WHERE active = 1;
CREATE TABLE IF NOT EXISTS catalog_items (
    revision_id TEXT NOT NULL REFERENCES catalog_revisions(revision_id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    source_path TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    PRIMARY KEY (revision_id, item_id)
);
CREATE TABLE IF NOT EXISTS catalog_texts (
    revision_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    locale TEXT NOT NULL,
    name TEXT NOT NULL,
    short_name TEXT,
    description TEXT,
    PRIMARY KEY (revision_id, item_id, locale),
    FOREIGN KEY (revision_id, item_id) REFERENCES catalog_items(revision_id, item_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS catalog_aliases (
    revision_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    locale TEXT NOT NULL,
    alias TEXT NOT NULL,
    normalized_alias TEXT NOT NULL,
    PRIMARY KEY (revision_id, item_id, locale, normalized_alias),
    FOREIGN KEY (revision_id, item_id) REFERENCES catalog_items(revision_id, item_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS catalog_categories (
    revision_id TEXT NOT NULL REFERENCES catalog_revisions(revision_id) ON DELETE CASCADE,
    category_id TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    PRIMARY KEY (revision_id, category_id)
);
CREATE TABLE IF NOT EXISTS catalog_slots (
    revision_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    slot_id TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    PRIMARY KEY (revision_id, item_id, slot_id),
    FOREIGN KEY (revision_id, item_id) REFERENCES catalog_items(revision_id, item_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS catalog_relationships (
    revision_id TEXT NOT NULL,
    source_item_id TEXT NOT NULL,
    relation_type TEXT NOT NULL,
    target_kind TEXT NOT NULL,
    target_id TEXT NOT NULL,
    slot_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (revision_id, source_item_id, relation_type, target_kind, target_id, slot_id),
    FOREIGN KEY (revision_id, source_item_id) REFERENCES catalog_items(revision_id, item_id) ON DELETE CASCADE
);
"""

MIGRATION_002 = """
ALTER TABLE catalog_items
    ADD COLUMN width INTEGER NOT NULL DEFAULT 1
    CHECK (width BETWEEN 1 AND 2147483647);
ALTER TABLE catalog_items
    ADD COLUMN height INTEGER NOT NULL DEFAULT 1
    CHECK (height BETWEEN 1 AND 2147483647);
ALTER TABLE catalog_items
    ADD COLUMN stack_max_size INTEGER NOT NULL DEFAULT 1
    CHECK (stack_max_size BETWEEN 1 AND 2147483647);
ALTER TABLE catalog_slots
    ADD COLUMN required INTEGER NOT NULL DEFAULT 0
    CHECK (required IN (0, 1));

CREATE INDEX catalog_text_lookup ON catalog_texts(locale, name, item_id);
CREATE INDEX catalog_alias_lookup ON catalog_aliases(locale, normalized_alias, item_id);
CREATE INDEX catalog_relationship_source
    ON catalog_relationships(revision_id, source_item_id, relation_type, slot_id);
CREATE INDEX catalog_relationship_target
    ON catalog_relationships(revision_id, target_kind, target_id, relation_type);

CREATE TABLE economy_generations (
    generation_id TEXT PRIMARY KEY,
    catalog_revision_id TEXT NOT NULL REFERENCES catalog_revisions(revision_id),
    mode TEXT NOT NULL CHECK (mode IN ('pve', 'pvp', 'pvps')),
    content_sha256 TEXT NOT NULL,
    source_fetched_at TEXT NOT NULL,
    source_label TEXT NOT NULL DEFAULT 'unspecified',
    published_at TEXT NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0, 1)),
    UNIQUE (generation_id, mode, catalog_revision_id)
);
CREATE UNIQUE INDEX economy_one_active_generation_per_mode
    ON economy_generations(mode) WHERE active = 1;
CREATE INDEX economy_generation_catalog
    ON economy_generations(catalog_revision_id, mode, published_at);

CREATE TABLE economy_quotes (
    generation_id TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('pve', 'pvp', 'pvps')),
    catalog_revision_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('flea', 'trader_cash', 'barter')),
    evidence_key TEXT NOT NULL DEFAULT '',
    unit_price_rub INTEGER CHECK (unit_price_rub BETWEEN 0 AND 9223372036854775807),
    missing_reason TEXT,
    buy_limit INTEGER CHECK (buy_limit BETWEEN 1 AND 2147483647),
    evidence_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (generation_id, item_id, source, evidence_key),
    FOREIGN KEY (generation_id, mode, catalog_revision_id)
        REFERENCES economy_generations(generation_id, mode, catalog_revision_id) ON DELETE CASCADE,
    FOREIGN KEY (catalog_revision_id, item_id)
        REFERENCES catalog_items(revision_id, item_id),
    CHECK (
        (unit_price_rub IS NOT NULL AND missing_reason IS NULL)
        OR
        (unit_price_rub IS NULL AND missing_reason IS NOT NULL AND length(trim(missing_reason)) > 0)
    )
);
CREATE INDEX economy_quote_lookup
    ON economy_quotes(mode, generation_id, item_id, source);

CREATE TABLE economy_barters (
    generation_id TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('pve', 'pvp', 'pvps')),
    catalog_revision_id TEXT NOT NULL,
    barter_id TEXT NOT NULL,
    output_item_id TEXT NOT NULL,
    output_count INTEGER NOT NULL CHECK (output_count BETWEEN 1 AND 2147483647),
    trader_id TEXT,
    trader_level INTEGER CHECK (trader_level BETWEEN 1 AND 2147483647),
    task_id TEXT,
    buy_limit INTEGER CHECK (buy_limit BETWEEN 1 AND 2147483647),
    evidence_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (generation_id, barter_id),
    FOREIGN KEY (generation_id, mode, catalog_revision_id)
        REFERENCES economy_generations(generation_id, mode, catalog_revision_id) ON DELETE CASCADE,
    FOREIGN KEY (catalog_revision_id, output_item_id)
        REFERENCES catalog_items(revision_id, item_id)
);
CREATE INDEX economy_barter_output_lookup
    ON economy_barters(mode, generation_id, output_item_id);

CREATE TABLE economy_fees (
    generation_id TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('pve', 'pvp', 'pvps')),
    catalog_revision_id TEXT NOT NULL,
    fee_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 2147483647),
    fee_rub INTEGER CHECK (fee_rub BETWEEN 0 AND 9223372036854775807),
    missing_reason TEXT,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (generation_id, fee_id),
    FOREIGN KEY (generation_id, mode, catalog_revision_id)
        REFERENCES economy_generations(generation_id, mode, catalog_revision_id) ON DELETE CASCADE,
    FOREIGN KEY (catalog_revision_id, item_id)
        REFERENCES catalog_items(revision_id, item_id),
    CHECK (
        (fee_rub IS NOT NULL AND missing_reason IS NULL)
        OR
        (fee_rub IS NULL AND missing_reason IS NOT NULL AND length(trim(missing_reason)) > 0)
    )
);
CREATE INDEX economy_fee_item_lookup
    ON economy_fees(mode, generation_id, item_id);

CREATE TABLE economy_price_history (
    generation_id TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('pve', 'pvp', 'pvps')),
    catalog_revision_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('flea', 'trader_cash', 'barter')),
    observed_at TEXT NOT NULL,
    unit_price_rub INTEGER NOT NULL
        CHECK (unit_price_rub BETWEEN 0 AND 9223372036854775807),
    evidence_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (generation_id, item_id, source, observed_at),
    FOREIGN KEY (generation_id, mode, catalog_revision_id)
        REFERENCES economy_generations(generation_id, mode, catalog_revision_id) ON DELETE CASCADE,
    FOREIGN KEY (catalog_revision_id, item_id)
        REFERENCES catalog_items(revision_id, item_id)
);
CREATE INDEX economy_history_lookup
    ON economy_price_history(mode, item_id, observed_at, generation_id);

CREATE TABLE profile_profiles (
    profile_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL CHECK (length(trim(display_name)) > 0),
    created_at TEXT NOT NULL
);

CREATE TABLE profile_revisions (
    revision_id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES profile_profiles(profile_id) ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK (mode IN ('pve', 'pvp', 'pvps')),
    content_sha256 TEXT NOT NULL,
    player_level INTEGER NOT NULL CHECK (player_level BETWEEN 1 AND 2147483647),
    flea_access INTEGER NOT NULL CHECK (flea_access IN (0, 1)),
    created_at TEXT NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0, 1)),
    UNIQUE (revision_id, profile_id, mode)
);
CREATE UNIQUE INDEX profile_one_active_revision_per_mode
    ON profile_revisions(profile_id, mode) WHERE active = 1;
CREATE INDEX profile_revision_lookup
    ON profile_revisions(profile_id, mode, created_at);

CREATE TABLE profile_trader_levels (
    revision_id TEXT NOT NULL,
    profile_id TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('pve', 'pvp', 'pvps')),
    trader_id TEXT NOT NULL,
    trader_level INTEGER NOT NULL CHECK (trader_level BETWEEN 1 AND 2147483647),
    PRIMARY KEY (revision_id, trader_id),
    FOREIGN KEY (revision_id, profile_id, mode)
        REFERENCES profile_revisions(revision_id, profile_id, mode) ON DELETE CASCADE
);

CREATE TABLE profile_task_states (
    revision_id TEXT NOT NULL,
    profile_id TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('pve', 'pvp', 'pvps')),
    task_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (length(trim(state)) > 0),
    PRIMARY KEY (revision_id, task_id),
    FOREIGN KEY (revision_id, profile_id, mode)
        REFERENCES profile_revisions(revision_id, profile_id, mode) ON DELETE CASCADE
);
"""

MIGRATION_003 = """
ALTER TABLE catalog_revisions RENAME COLUMN manifest_hash TO migration_legacy_hash;
ALTER TABLE catalog_revisions ADD COLUMN source_manifest_hash TEXT;
ALTER TABLE catalog_revisions ADD COLUMN content_sha256 TEXT;
ALTER TABLE catalog_revisions ADD COLUMN numeric_content_sha256 TEXT;
ALTER TABLE catalog_revisions
    ADD COLUMN m2_eligible INTEGER NOT NULL DEFAULT 0 CHECK (m2_eligible IN (0, 1));

ALTER TABLE economy_quotes
    ADD COLUMN trader_id TEXT CHECK (trader_id IS NULL OR length(trim(trader_id)) > 0);
ALTER TABLE economy_quotes
    ADD COLUMN required_trader_level INTEGER
    CHECK (required_trader_level IS NULL OR required_trader_level BETWEEN 1 AND 2147483647);
ALTER TABLE economy_quotes
    ADD COLUMN task_unlock_id TEXT
    CHECK (task_unlock_id IS NULL OR length(trim(task_unlock_id)) > 0);
ALTER TABLE economy_quotes
    ADD COLUMN min_player_level INTEGER
    CHECK (min_player_level IS NULL OR min_player_level BETWEEN 0 AND 10000);
ALTER TABLE economy_quotes
    ADD COLUMN no_flea INTEGER NOT NULL DEFAULT 0 CHECK (no_flea IN (0, 1));
ALTER TABLE economy_quotes
    ADD COLUMN allowed_editions_json TEXT NOT NULL DEFAULT '[]'
    CHECK (json_valid(allowed_editions_json) AND json_type(allowed_editions_json) = 'array');
ALTER TABLE economy_barters
    ADD COLUMN allowed_editions_json TEXT NOT NULL DEFAULT '[]'
    CHECK (json_valid(allowed_editions_json) AND json_type(allowed_editions_json) = 'array');

CREATE UNIQUE INDEX catalog_source_manifest_identity
    ON catalog_revisions(source_manifest_hash) WHERE source_manifest_hash IS NOT NULL;
CREATE INDEX catalog_m2_active_revision
    ON catalog_revisions(active, m2_eligible, revision_id);

-- A v1/v2 manifest hash is a source identity only when an import run proves it.
UPDATE catalog_revisions
SET source_manifest_hash = migration_legacy_hash
WHERE EXISTS (
    SELECT 1
    FROM platform_import_runs AS import_run
    WHERE import_run.manifest_hash = catalog_revisions.migration_legacy_hash
);

-- Replace v2's placeholder dimensions only when the persisted source JSON has
-- all three exact positive integer fields.  Old revisions remain ineligible:
-- they have no trustworthy revision-level content identities.
UPDATE catalog_items
SET width = CAST(json_extract(raw_json, '$.width') AS INTEGER),
    height = CAST(json_extract(raw_json, '$.height') AS INTEGER),
    stack_max_size = CAST(json_extract(raw_json, '$.stackMaxSize') AS INTEGER)
WHERE json_valid(raw_json)
  AND json_type(raw_json, '$.width') = 'integer'
  AND json_type(raw_json, '$.height') = 'integer'
  AND json_type(raw_json, '$.stackMaxSize') = 'integer'
  AND json_extract(raw_json, '$.width') BETWEEN 1 AND 2147483647
  AND json_extract(raw_json, '$.height') BETWEEN 1 AND 2147483647
  AND json_extract(raw_json, '$.stackMaxSize') BETWEEN 1 AND 2147483647;

CREATE UNIQUE INDEX economy_barter_parent_identity
    ON economy_barters(generation_id, mode, catalog_revision_id, barter_id);
CREATE TABLE economy_barter_inputs (
    generation_id TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('pve', 'pvp', 'pvps')),
    catalog_revision_id TEXT NOT NULL,
    barter_id TEXT NOT NULL,
    input_item_id TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 2147483647),
    PRIMARY KEY (generation_id, barter_id, input_item_id),
    FOREIGN KEY (generation_id, mode, catalog_revision_id, barter_id)
        REFERENCES economy_barters(generation_id, mode, catalog_revision_id, barter_id)
        ON DELETE CASCADE,
    FOREIGN KEY (catalog_revision_id, input_item_id)
        REFERENCES catalog_items(revision_id, item_id)
);
CREATE INDEX economy_barter_input_lookup
    ON economy_barter_inputs(mode, generation_id, input_item_id);

CREATE TRIGGER economy_generation_requires_m2_catalog_insert
BEFORE INSERT ON economy_generations
FOR EACH ROW
WHEN NOT EXISTS (
    SELECT 1 FROM catalog_revisions
    WHERE revision_id = NEW.catalog_revision_id AND m2_eligible = 1
)
BEGIN
    SELECT RAISE(ABORT, 'catalog_revision_not_m2_eligible');
END;

CREATE TRIGGER economy_generation_requires_m2_catalog_update
BEFORE UPDATE OF catalog_revision_id ON economy_generations
FOR EACH ROW
WHEN NOT EXISTS (
    SELECT 1 FROM catalog_revisions
    WHERE revision_id = NEW.catalog_revision_id AND m2_eligible = 1
)
BEGIN
    SELECT RAISE(ABORT, 'catalog_revision_not_m2_eligible');
END;
"""

MIGRATION_004 = """
CREATE TABLE economy_routes (
    cache_key TEXT PRIMARY KEY CHECK (length(cache_key) = 64),
    schema_version INTEGER NOT NULL CHECK (schema_version BETWEEN 1 AND 2147483647),
    mode TEXT NOT NULL CHECK (mode IN ('pve', 'pvp', 'pvps')),
    catalog_revision_id TEXT NOT NULL,
    economy_generation_id TEXT NOT NULL,
    profile_revision_id TEXT REFERENCES profile_revisions(revision_id),
    rules_version TEXT NOT NULL CHECK (length(trim(rules_version)) > 0),
    computation_context_identity TEXT NOT NULL CHECK (length(computation_context_identity) = 64),
    parameters_json TEXT NOT NULL
        CHECK (json_valid(parameters_json) AND json_type(parameters_json) = 'object'),
    parameters_identity TEXT NOT NULL CHECK (length(parameters_identity) = 64),
    item_id TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 10000),
    source_policy TEXT NOT NULL CHECK (source_policy IN ('mixed', 'flea', 'trader')),
    availability_mode TEXT NOT NULL CHECK (availability_mode IN ('player', 'ignore_unlocks')),
    max_depth INTEGER NOT NULL CHECK (max_depth BETWEEN 0 AND 5),
    result_json TEXT NOT NULL CHECK (json_valid(result_json) AND json_type(result_json) = 'object'),
    result_sha256 TEXT NOT NULL CHECK (length(result_sha256) = 64),
    created_at TEXT NOT NULL,
    accessed_at TEXT NOT NULL,
    FOREIGN KEY (economy_generation_id, mode, catalog_revision_id)
        REFERENCES economy_generations(generation_id, mode, catalog_revision_id) ON DELETE CASCADE,
    FOREIGN KEY (catalog_revision_id, item_id)
        REFERENCES catalog_items(revision_id, item_id)
);
CREATE INDEX economy_route_lru
    ON economy_routes(accessed_at, created_at, cache_key);
CREATE INDEX economy_route_generation
    ON economy_routes(mode, economy_generation_id, cache_key);
"""

MIGRATION_005 = """
ALTER TABLE economy_fees RENAME COLUMN quantity TO count;
ALTER TABLE economy_fees
    ADD COLUMN base_price_rub INTEGER
    CHECK (base_price_rub IS NULL OR base_price_rub BETWEEN 0 AND 9223372036854775807);
ALTER TABLE economy_fees
    ADD COLUMN sell_price_rub INTEGER
    CHECK (sell_price_rub IS NULL OR sell_price_rub BETWEEN 0 AND 9223372036854775807);
ALTER TABLE economy_fees
    ADD COLUMN require_all INTEGER NOT NULL DEFAULT 0 CHECK (require_all IN (0, 1));
ALTER TABLE economy_fees
    ADD COLUMN formula_version INTEGER NOT NULL DEFAULT 1
    CHECK (formula_version BETWEEN 1 AND 2147483647);

DROP INDEX economy_history_lookup;
ALTER TABLE economy_price_history RENAME TO economy_price_history_v4;
CREATE TABLE economy_price_history (
    generation_id TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('pve', 'pvp', 'pvps')),
    catalog_revision_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('flea', 'trader_cash', 'barter')),
    observed_at TEXT NOT NULL,
    unit_price_rub INTEGER CHECK (unit_price_rub BETWEEN 0 AND 9223372036854775807),
    missing_reason TEXT,
    offer_count INTEGER CHECK (offer_count BETWEEN 0 AND 2147483647),
    evidence_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (generation_id, item_id, source, observed_at),
    FOREIGN KEY (generation_id, mode, catalog_revision_id)
        REFERENCES economy_generations(generation_id, mode, catalog_revision_id) ON DELETE CASCADE,
    FOREIGN KEY (catalog_revision_id, item_id)
        REFERENCES catalog_items(revision_id, item_id),
    CHECK (
        (unit_price_rub IS NOT NULL AND missing_reason IS NULL)
        OR
        (unit_price_rub IS NULL AND missing_reason IS NOT NULL AND length(trim(missing_reason)) > 0)
    )
);
INSERT INTO economy_price_history(
    generation_id, mode, catalog_revision_id, item_id, source, observed_at,
    unit_price_rub, missing_reason, offer_count, evidence_json
)
SELECT generation_id, mode, catalog_revision_id, item_id, source, observed_at,
       unit_price_rub, NULL, NULL, evidence_json
FROM economy_price_history_v4;
DROP TABLE economy_price_history_v4;
CREATE INDEX economy_history_lookup
    ON economy_price_history(mode, item_id, observed_at, generation_id);
"""

MIGRATION_006 = """
CREATE TABLE economy_trader_sell_offers (
    generation_id TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('pve', 'pvp', 'pvps')),
    catalog_revision_id TEXT NOT NULL,
    offer_id TEXT NOT NULL CHECK (length(trim(offer_id)) > 0),
    item_id TEXT NOT NULL,
    trader_id TEXT NOT NULL CHECK (length(trim(trader_id)) > 0),
    price_rub INTEGER CHECK (price_rub BETWEEN 0 AND 9223372036854775807),
    original_price INTEGER CHECK (original_price BETWEEN 0 AND 9223372036854775807),
    currency TEXT NOT NULL CHECK (length(trim(currency)) > 0),
    legal INTEGER NOT NULL CHECK (legal IN (0, 1)),
    missing_reason TEXT,
    unavailable_reason TEXT,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (generation_id, offer_id),
    FOREIGN KEY (generation_id, mode, catalog_revision_id)
        REFERENCES economy_generations(generation_id, mode, catalog_revision_id) ON DELETE CASCADE,
    FOREIGN KEY (catalog_revision_id, item_id)
        REFERENCES catalog_items(revision_id, item_id),
    CHECK (
        (price_rub IS NOT NULL AND missing_reason IS NULL)
        OR
        (price_rub IS NULL AND missing_reason IS NOT NULL AND length(trim(missing_reason)) > 0)
    ),
    CHECK (
        (legal = 1 AND unavailable_reason IS NULL)
        OR
        (legal = 0 AND unavailable_reason IS NOT NULL AND length(trim(unavailable_reason)) > 0)
    )
);
CREATE INDEX economy_trader_sell_item_lookup
    ON economy_trader_sell_offers(mode, generation_id, item_id, price_rub, offer_id);
"""

MIGRATION_007 = """
ALTER TABLE profile_revisions
    ADD COLUMN edition TEXT
    CHECK (edition IS NULL OR length(trim(edition)) > 0);
"""

MIGRATION_008 = """
ALTER TABLE economy_quotes
    ADD COLUMN last_low_price_rub INTEGER
    CHECK (last_low_price_rub IS NULL OR last_low_price_rub BETWEEN 1 AND 9223372036854775807);
ALTER TABLE economy_quotes
    ADD COLUMN avg_24h_price_rub INTEGER
    CHECK (avg_24h_price_rub IS NULL OR avg_24h_price_rub BETWEEN 1 AND 9223372036854775807);
ALTER TABLE economy_quotes
    ADD COLUMN offer_count INTEGER
    CHECK (offer_count IS NULL OR offer_count BETWEEN 0 AND 2147483647);
"""

MIGRATION_009 = """
CREATE TABLE loadout_plans (
    plan_id TEXT PRIMARY KEY CHECK (length(trim(plan_id)) > 0),
    mode TEXT NOT NULL CHECK (mode IN ('pve', 'pvp', 'pvps')),
    profile_revision_id TEXT REFERENCES profile_revisions(revision_id),
    root_item_id TEXT NOT NULL,
    plan_kind TEXT NOT NULL CHECK (plan_kind IN ('from_zero', 'default_preset', 'manual')),
    request_json TEXT NOT NULL CHECK (json_valid(request_json) AND json_type(request_json) = 'object'),
    request_sha256 TEXT NOT NULL CHECK (length(request_sha256) = 64),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX loadout_plan_lookup ON loadout_plans(mode, root_item_id, updated_at, plan_id);

CREATE TABLE loadout_results (
    result_id TEXT PRIMARY KEY CHECK (length(result_id) = 64),
    plan_id TEXT REFERENCES loadout_plans(plan_id),
    parent_result_id TEXT REFERENCES loadout_results(result_id),
    mode TEXT NOT NULL CHECK (mode IN ('pve', 'pvp', 'pvps')),
    context_schema_version INTEGER NOT NULL CHECK (context_schema_version BETWEEN 1 AND 2147483647),
    catalog_revision_id TEXT NOT NULL,
    economy_generation_id TEXT NOT NULL,
    profile_revision_id TEXT REFERENCES profile_revisions(revision_id),
    rules_version TEXT NOT NULL CHECK (length(trim(rules_version)) > 0),
    parameters_json TEXT NOT NULL CHECK (json_valid(parameters_json) AND json_type(parameters_json) = 'object'),
    computation_context_identity TEXT NOT NULL CHECK (length(computation_context_identity) = 64),
    solution_id TEXT NOT NULL CHECK (length(solution_id) = 64),
    request_json TEXT NOT NULL CHECK (json_valid(request_json) AND json_type(request_json) = 'object'),
    request_sha256 TEXT NOT NULL CHECK (length(request_sha256) = 64),
    valid INTEGER NOT NULL CHECK (valid IN (0, 1)),
    violation_codes_json TEXT NOT NULL
        CHECK (json_valid(violation_codes_json) AND json_type(violation_codes_json) = 'array'),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json) AND json_type(payload_json) = 'object'),
    payload_sha256 TEXT NOT NULL CHECK (length(payload_sha256) = 64),
    created_at TEXT NOT NULL,
    UNIQUE (result_id, catalog_revision_id),
    FOREIGN KEY (economy_generation_id, mode, catalog_revision_id)
        REFERENCES economy_generations(generation_id, mode, catalog_revision_id),
    CHECK (
        (valid = 1 AND json_array_length(violation_codes_json) = 0)
        OR
        (valid = 0 AND json_array_length(violation_codes_json) > 0)
    )
);
CREATE INDEX loadout_result_context
    ON loadout_results(mode, catalog_revision_id, economy_generation_id, created_at, result_id);
CREATE INDEX loadout_result_solution ON loadout_results(solution_id, result_id);

CREATE TABLE loadout_procurement_batches (
    result_id TEXT NOT NULL REFERENCES loadout_results(result_id) ON DELETE RESTRICT,
    batch_id TEXT NOT NULL CHECK (length(trim(batch_id)) > 0),
    source_kind TEXT NOT NULL CHECK (source_kind IN ('route', 'default_preset')),
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 2147483647),
    gross_cost_rub INTEGER NOT NULL CHECK (gross_cost_rub BETWEEN 0 AND 9223372036854775807),
    recovery_rub INTEGER NOT NULL CHECK (recovery_rub BETWEEN 0 AND 9223372036854775807),
    net_cost_rub INTEGER NOT NULL CHECK (net_cost_rub BETWEEN 0 AND 9223372036854775807),
    evidence_json TEXT NOT NULL CHECK (json_valid(evidence_json) AND json_type(evidence_json) = 'object'),
    PRIMARY KEY (result_id, batch_id),
    CHECK (net_cost_rub = max(gross_cost_rub - recovery_rub, 0))
);

CREATE TABLE loadout_result_nodes (
    result_id TEXT NOT NULL,
    catalog_revision_id TEXT NOT NULL,
    instance_id TEXT NOT NULL CHECK (length(instance_id) = 64),
    parent_instance_id TEXT,
    slot_id TEXT,
    item_id TEXT NOT NULL,
    path_key TEXT NOT NULL CHECK (length(trim(path_key)) > 0),
    occurrence INTEGER NOT NULL CHECK (occurrence BETWEEN 0 AND 2147483647),
    procurement_batch_id TEXT,
    PRIMARY KEY (result_id, instance_id),
    UNIQUE (result_id, path_key),
    FOREIGN KEY (result_id, catalog_revision_id)
        REFERENCES loadout_results(result_id, catalog_revision_id) ON DELETE RESTRICT,
    FOREIGN KEY (catalog_revision_id, item_id)
        REFERENCES catalog_items(revision_id, item_id),
    FOREIGN KEY (result_id, parent_instance_id)
        REFERENCES loadout_result_nodes(result_id, instance_id),
    FOREIGN KEY (result_id, procurement_batch_id)
        REFERENCES loadout_procurement_batches(result_id, batch_id),
    CHECK (
        (parent_instance_id IS NULL AND slot_id IS NULL)
        OR
        (parent_instance_id IS NOT NULL AND slot_id IS NOT NULL AND length(trim(slot_id)) > 0)
    )
);
CREATE INDEX loadout_result_node_item ON loadout_result_nodes(result_id, item_id, path_key);

CREATE TABLE loadout_sensitivity_runs (
    sensitivity_id TEXT PRIMARY KEY CHECK (length(sensitivity_id) = 64),
    result_id TEXT REFERENCES loadout_results(result_id),
    mode TEXT NOT NULL CHECK (mode IN ('pve', 'pvp', 'pvps')),
    context_schema_version INTEGER NOT NULL CHECK (context_schema_version BETWEEN 1 AND 2147483647),
    catalog_revision_id TEXT NOT NULL,
    economy_generation_id TEXT NOT NULL,
    profile_revision_id TEXT REFERENCES profile_revisions(revision_id),
    rules_version TEXT NOT NULL CHECK (length(trim(rules_version)) > 0),
    parameters_json TEXT NOT NULL CHECK (json_valid(parameters_json) AND json_type(parameters_json) = 'object'),
    computation_context_identity TEXT NOT NULL CHECK (length(computation_context_identity) = 64),
    request_json TEXT NOT NULL CHECK (json_valid(request_json) AND json_type(request_json) = 'object'),
    request_sha256 TEXT NOT NULL CHECK (length(request_sha256) = 64),
    status TEXT NOT NULL CHECK (status IN ('complete', 'partial', 'cancelled', 'failed')),
    boundaries_proven INTEGER NOT NULL CHECK (boundaries_proven IN (0, 1)),
    created_at TEXT NOT NULL,
    FOREIGN KEY (economy_generation_id, mode, catalog_revision_id)
        REFERENCES economy_generations(generation_id, mode, catalog_revision_id)
);

CREATE TABLE loadout_sensitivity_points (
    sensitivity_id TEXT NOT NULL REFERENCES loadout_sensitivity_runs(sensitivity_id) ON DELETE RESTRICT,
    axis TEXT NOT NULL CHECK (axis IN ('budget', 'recoil_weight')),
    point_index INTEGER NOT NULL CHECK (point_index BETWEEN -50 AND 2147483647),
    requested_value TEXT NOT NULL CHECK (length(trim(requested_value)) > 0),
    solution_id TEXT,
    proof_status TEXT NOT NULL CHECK (proof_status IN ('optimal', 'feasible', 'infeasible', 'unknown', 'cancelled')),
    selectable INTEGER NOT NULL CHECK (selectable IN (0, 1)),
    point_json TEXT NOT NULL CHECK (json_valid(point_json) AND json_type(point_json) = 'object'),
    PRIMARY KEY (sensitivity_id, axis, point_index),
    CHECK ((solution_id IS NULL AND selectable = 0) OR solution_id IS NOT NULL)
);

CREATE TRIGGER loadout_results_immutable_update
BEFORE UPDATE ON loadout_results BEGIN
    SELECT RAISE(ABORT, 'loadout_result_immutable');
END;
CREATE TRIGGER loadout_results_immutable_delete
BEFORE DELETE ON loadout_results BEGIN
    SELECT RAISE(ABORT, 'loadout_result_immutable');
END;
CREATE TRIGGER loadout_batches_immutable_update
BEFORE UPDATE ON loadout_procurement_batches BEGIN
    SELECT RAISE(ABORT, 'loadout_result_immutable');
END;
CREATE TRIGGER loadout_batches_immutable_delete
BEFORE DELETE ON loadout_procurement_batches BEGIN
    SELECT RAISE(ABORT, 'loadout_result_immutable');
END;
CREATE TRIGGER loadout_nodes_immutable_update
BEFORE UPDATE ON loadout_result_nodes BEGIN
    SELECT RAISE(ABORT, 'loadout_result_immutable');
END;
CREATE TRIGGER loadout_nodes_immutable_delete
BEFORE DELETE ON loadout_result_nodes BEGIN
    SELECT RAISE(ABORT, 'loadout_result_immutable');
END;
CREATE TRIGGER loadout_sensitivity_immutable_update
BEFORE UPDATE ON loadout_sensitivity_runs BEGIN
    SELECT RAISE(ABORT, 'loadout_sensitivity_immutable');
END;
CREATE TRIGGER loadout_sensitivity_immutable_delete
BEFORE DELETE ON loadout_sensitivity_runs BEGIN
    SELECT RAISE(ABORT, 'loadout_sensitivity_immutable');
END;
CREATE TRIGGER loadout_sensitivity_points_immutable_update
BEFORE UPDATE ON loadout_sensitivity_points BEGIN
    SELECT RAISE(ABORT, 'loadout_sensitivity_immutable');
END;
CREATE TRIGGER loadout_sensitivity_points_immutable_delete
BEFORE DELETE ON loadout_sensitivity_points BEGIN
    SELECT RAISE(ABORT, 'loadout_sensitivity_immutable');
END;
"""

MIGRATION_010 = """
ALTER TABLE catalog_revisions
    ADD COLUMN category_conflicts_complete INTEGER NOT NULL DEFAULT 0
    CHECK (category_conflicts_complete IN (0, 1));
ALTER TABLE catalog_revisions
    ADD COLUMN slot_conflicts_complete INTEGER NOT NULL DEFAULT 0
    CHECK (slot_conflicts_complete IN (0, 1));

CREATE TABLE loadout_result_seals (
    result_id TEXT PRIMARY KEY REFERENCES loadout_results(result_id) ON DELETE RESTRICT,
    sealed_at TEXT NOT NULL CHECK (length(trim(sealed_at)) > 0)
);
INSERT INTO loadout_result_seals(result_id, sealed_at)
    SELECT result_id, created_at FROM loadout_results;
CREATE TRIGGER loadout_result_seals_immutable_update
BEFORE UPDATE ON loadout_result_seals BEGIN
    SELECT RAISE(ABORT, 'loadout_result_immutable');
END;
CREATE TRIGGER loadout_result_seals_immutable_delete
BEFORE DELETE ON loadout_result_seals BEGIN
    SELECT RAISE(ABORT, 'loadout_result_immutable');
END;
CREATE TRIGGER loadout_batches_insert_requires_unsealed
BEFORE INSERT ON loadout_procurement_batches
WHEN EXISTS (SELECT 1 FROM loadout_result_seals WHERE result_id = NEW.result_id) BEGIN
    SELECT RAISE(ABORT, 'loadout_result_immutable');
END;
CREATE TRIGGER loadout_nodes_insert_requires_unsealed
BEFORE INSERT ON loadout_result_nodes
WHEN EXISTS (SELECT 1 FROM loadout_result_seals WHERE result_id = NEW.result_id) BEGIN
    SELECT RAISE(ABORT, 'loadout_result_immutable');
END;

CREATE TABLE loadout_sensitivity_seals (
    sensitivity_id TEXT PRIMARY KEY
        REFERENCES loadout_sensitivity_runs(sensitivity_id) ON DELETE RESTRICT,
    sealed_at TEXT NOT NULL CHECK (length(trim(sealed_at)) > 0)
);
INSERT INTO loadout_sensitivity_seals(sensitivity_id, sealed_at)
    SELECT sensitivity_id, created_at FROM loadout_sensitivity_runs;
CREATE TRIGGER loadout_sensitivity_seals_immutable_update
BEFORE UPDATE ON loadout_sensitivity_seals BEGIN
    SELECT RAISE(ABORT, 'loadout_sensitivity_immutable');
END;
CREATE TRIGGER loadout_sensitivity_seals_immutable_delete
BEFORE DELETE ON loadout_sensitivity_seals BEGIN
    SELECT RAISE(ABORT, 'loadout_sensitivity_immutable');
END;
CREATE TRIGGER loadout_sensitivity_points_insert_requires_unsealed
BEFORE INSERT ON loadout_sensitivity_points
WHEN EXISTS (
    SELECT 1 FROM loadout_sensitivity_seals WHERE sensitivity_id = NEW.sensitivity_id
) BEGIN
    SELECT RAISE(ABORT, 'loadout_sensitivity_immutable');
END;

CREATE TRIGGER loadout_result_parent_mode_guard
BEFORE INSERT ON loadout_results
WHEN NEW.parent_result_id IS NOT NULL AND EXISTS (
    SELECT 1 FROM loadout_results AS parent
    WHERE parent.result_id = NEW.parent_result_id AND parent.mode <> NEW.mode
) BEGIN
    SELECT RAISE(ABORT, 'loadout_parent_mode_mismatch');
END;
CREATE TRIGGER loadout_result_plan_scope_guard
BEFORE INSERT ON loadout_results
WHEN NEW.plan_id IS NOT NULL AND EXISTS (
    SELECT 1 FROM loadout_plans AS plan
    WHERE plan.plan_id = NEW.plan_id
      AND (plan.mode <> NEW.mode OR plan.profile_revision_id IS NOT NEW.profile_revision_id)
) BEGIN
    SELECT RAISE(ABORT, 'loadout_plan_scope_mismatch');
END;
CREATE TRIGGER loadout_result_profile_mode_guard
BEFORE INSERT ON loadout_results
WHEN NEW.profile_revision_id IS NOT NULL AND EXISTS (
    SELECT 1 FROM profile_revisions AS profile
    WHERE profile.revision_id = NEW.profile_revision_id AND profile.mode <> NEW.mode
) BEGIN
    SELECT RAISE(ABORT, 'loadout_profile_scope_mismatch');
END;
CREATE TRIGGER loadout_sensitivity_result_context_guard
BEFORE INSERT ON loadout_sensitivity_runs
WHEN NEW.result_id IS NOT NULL AND EXISTS (
    SELECT 1 FROM loadout_results AS result
    WHERE result.result_id = NEW.result_id
      AND result.computation_context_identity <> NEW.computation_context_identity
) BEGIN
    SELECT RAISE(ABORT, 'sensitivity_context_mismatch');
END;
"""

MIGRATION_011 = """
ALTER TABLE catalog_revisions
    ADD COLUMN loadout_attributes_complete INTEGER NOT NULL DEFAULT 0
    CHECK (loadout_attributes_complete IN (0, 1));
ALTER TABLE catalog_revisions
    ADD COLUMN attribute_scale INTEGER NOT NULL DEFAULT 1000
    CHECK (attribute_scale > 0 AND attribute_scale <= 9223372036854775807);

CREATE TABLE catalog_item_attributes (
    revision_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    attribute_name TEXT NOT NULL
        CHECK (length(attribute_name) > 0 AND attribute_name = trim(attribute_name)),
    value_scaled INTEGER NOT NULL
        CHECK (value_scaled BETWEEN -9223372036854775807 AND 9223372036854775807),
    PRIMARY KEY (revision_id, item_id, attribute_name),
    FOREIGN KEY (revision_id, item_id)
        REFERENCES catalog_items(revision_id, item_id) ON DELETE CASCADE
);
CREATE INDEX catalog_item_attributes_by_revision_item
    ON catalog_item_attributes(revision_id, item_id, attribute_name);
"""

MIGRATION_012 = """
INSERT INTO platform_results(result_id, module, schema_version, parent_result_id, payload_json, created_at)
SELECT result_id, 'loadout', context_schema_version, parent_result_id,
       json_object('domainResultId', result_id, 'kind', 'loadout'), created_at
FROM loadout_results
WHERE NOT EXISTS (
    SELECT 1 FROM platform_results AS platform WHERE platform.result_id = loadout_results.result_id
);

INSERT INTO platform_results(result_id, module, schema_version, parent_result_id, payload_json, created_at)
SELECT sensitivity_id, 'loadout_sensitivity', context_schema_version, result_id,
       json_object('domainResultId', sensitivity_id, 'kind', 'loadout_sensitivity'), created_at
FROM loadout_sensitivity_runs
WHERE NOT EXISTS (
    SELECT 1 FROM platform_results AS platform
    WHERE platform.result_id = loadout_sensitivity_runs.sensitivity_id
);

CREATE TRIGGER platform_results_immutable_update
BEFORE UPDATE ON platform_results BEGIN
    SELECT RAISE(ABORT, 'platform_result_immutable');
END;
CREATE TRIGGER platform_results_immutable_delete
BEFORE DELETE ON platform_results BEGIN
    SELECT RAISE(ABORT, 'platform_result_immutable');
END;

CREATE TRIGGER loadout_sensitivity_profile_mode_guard
BEFORE INSERT ON loadout_sensitivity_runs
WHEN NEW.profile_revision_id IS NOT NULL AND EXISTS (
    SELECT 1 FROM profile_revisions AS profile
    WHERE profile.revision_id = NEW.profile_revision_id AND profile.mode <> NEW.mode
) BEGIN
    SELECT RAISE(ABORT, 'loadout_profile_scope_mismatch');
END;
"""

MIGRATION_013 = """
ALTER TABLE catalog_revisions
    ADD COLUMN presets_complete INTEGER NOT NULL DEFAULT 0
    CHECK (presets_complete IN (0, 1));

CREATE TABLE catalog_item_types (
    revision_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    item_type TEXT NOT NULL
        CHECK (length(item_type) > 0 AND item_type = trim(item_type)),
    PRIMARY KEY (revision_id, item_id, item_type),
    FOREIGN KEY (revision_id, item_id)
        REFERENCES catalog_items(revision_id, item_id) ON DELETE CASCADE
);

CREATE TABLE catalog_presets (
    revision_id TEXT NOT NULL,
    preset_id TEXT NOT NULL CHECK (length(trim(preset_id)) > 0),
    base_item_id TEXT NOT NULL,
    is_default INTEGER NOT NULL CHECK (is_default IN (0, 1)),
    content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),
    PRIMARY KEY (revision_id, preset_id),
    FOREIGN KEY (revision_id, base_item_id)
        REFERENCES catalog_items(revision_id, item_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX catalog_one_default_preset_per_base
    ON catalog_presets(revision_id, base_item_id) WHERE is_default = 1;

CREATE TABLE catalog_preset_contents (
    revision_id TEXT NOT NULL,
    preset_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 2147483647),
    PRIMARY KEY (revision_id, preset_id, item_id),
    FOREIGN KEY (revision_id, preset_id)
        REFERENCES catalog_presets(revision_id, preset_id) ON DELETE CASCADE,
    FOREIGN KEY (revision_id, item_id)
        REFERENCES catalog_items(revision_id, item_id) ON DELETE CASCADE
);
CREATE INDEX catalog_default_preset_lookup
    ON catalog_presets(revision_id, base_item_id, is_default, preset_id);
"""

MIGRATION_014 = """
CREATE TABLE catalog_head_taxonomies (
    revision_id TEXT PRIMARY KEY
        REFERENCES catalog_revisions(revision_id) ON DELETE CASCADE,
    taxonomy_version TEXT
        CHECK (
            taxonomy_version IS NULL OR
            (length(taxonomy_version) > 0 AND taxonomy_version = trim(taxonomy_version))
        ),
    catalog_content_sha256 TEXT,
    content_sha256 TEXT
        CHECK (content_sha256 IS NULL OR length(content_sha256) = 64),
    declared_roles_json TEXT NOT NULL,
    complete INTEGER NOT NULL CHECK (complete IN (0, 1)),
    CHECK (
        complete = 0 OR (
            taxonomy_version IS NOT NULL AND
            length(catalog_content_sha256) = 64 AND
            content_sha256 IS NOT NULL
        )
    )
);

CREATE TABLE catalog_head_taxonomy_roles (
    revision_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (
        role IN (
            'attachment', 'eye_coverage', 'face_cover', 'headset',
            'headset_blocking', 'helmet', 'night_vision', 'thermal'
        )
    ),
    category_id TEXT NOT NULL
        CHECK (length(category_id) > 0 AND category_id = trim(category_id)),
    PRIMARY KEY (revision_id, role, category_id),
    FOREIGN KEY (revision_id)
        REFERENCES catalog_head_taxonomies(revision_id) ON DELETE CASCADE,
    FOREIGN KEY (revision_id, category_id)
        REFERENCES catalog_categories(revision_id, category_id) ON DELETE CASCADE
);
CREATE INDEX catalog_head_taxonomy_roles_by_revision
    ON catalog_head_taxonomy_roles(revision_id, role, category_id);

INSERT INTO catalog_head_taxonomies(
    revision_id, taxonomy_version, catalog_content_sha256,
    content_sha256, declared_roles_json, complete
)
SELECT revision_id, NULL, content_sha256, NULL, '[]', 0
FROM catalog_revisions;
"""

MIGRATION_015 = """
CREATE TABLE loadout_result_idempotency_keys (
    idempotency_key TEXT PRIMARY KEY
        CHECK (length(idempotency_key) > 0 AND idempotency_key = trim(idempotency_key)),
    result_id TEXT NOT NULL
        REFERENCES loadout_results(result_id) ON DELETE RESTRICT,
    created_at TEXT NOT NULL
        CHECK (length(created_at) > 0 AND created_at = trim(created_at))
);
CREATE INDEX loadout_result_idempotency_by_result
    ON loadout_result_idempotency_keys(result_id, idempotency_key);

CREATE TRIGGER loadout_result_idempotency_immutable_update
BEFORE UPDATE ON loadout_result_idempotency_keys BEGIN
    SELECT RAISE(ABORT, 'loadout_result_idempotency_immutable');
END;
CREATE TRIGGER loadout_result_idempotency_immutable_delete
BEFORE DELETE ON loadout_result_idempotency_keys BEGIN
    SELECT RAISE(ABORT, 'loadout_result_idempotency_immutable');
END;
"""

MIGRATION_016 = """
CREATE TABLE loadout_delivery_receipts (
    idempotency_key TEXT PRIMARY KEY
        REFERENCES loadout_result_idempotency_keys(idempotency_key) ON DELETE RESTRICT,
    result_id TEXT NOT NULL
        REFERENCES loadout_results(result_id) ON DELETE RESTRICT,
    export_count INTEGER NOT NULL CHECK (export_count BETWEEN 0 AND 2147483647),
    created_at TEXT NOT NULL
        CHECK (length(created_at) > 0 AND created_at = trim(created_at))
);
CREATE TABLE loadout_delivery_exports (
    idempotency_key TEXT NOT NULL
        REFERENCES loadout_delivery_receipts(idempotency_key) ON DELETE RESTRICT,
    ordinal INTEGER NOT NULL CHECK (ordinal BETWEEN 0 AND 2147483647),
    format TEXT NOT NULL CHECK (format IN ('json', 'markdown')),
    target_path TEXT NOT NULL CHECK (length(target_path) > 0),
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    byte_count INTEGER NOT NULL CHECK (byte_count >= 0),
    PRIMARY KEY (idempotency_key, ordinal)
);

CREATE TRIGGER loadout_delivery_receipts_immutable_update
BEFORE UPDATE ON loadout_delivery_receipts BEGIN
    SELECT RAISE(ABORT, 'loadout_delivery_receipt_immutable');
END;
CREATE TRIGGER loadout_delivery_receipts_immutable_delete
BEFORE DELETE ON loadout_delivery_receipts BEGIN
    SELECT RAISE(ABORT, 'loadout_delivery_receipt_immutable');
END;
CREATE TRIGGER loadout_delivery_exports_immutable_update
BEFORE UPDATE ON loadout_delivery_exports BEGIN
    SELECT RAISE(ABORT, 'loadout_delivery_export_immutable');
END;
CREATE TRIGGER loadout_delivery_exports_immutable_delete
BEFORE DELETE ON loadout_delivery_exports BEGIN
    SELECT RAISE(ABORT, 'loadout_delivery_export_immutable');
END;
"""

MIGRATION_017 = MARKET_SCHEMA_SQL
MIGRATIONS: dict[int, str] = {
    1: MIGRATION_001,
    2: MIGRATION_002,
    3: MIGRATION_003,
    4: MIGRATION_004,
    5: MIGRATION_005,
    6: MIGRATION_006,
    7: MIGRATION_007,
    8: MIGRATION_008,
    9: MIGRATION_009,
    10: MIGRATION_010,
    11: MIGRATION_011,
    12: MIGRATION_012,
    13: MIGRATION_013,
    14: MIGRATION_014,
    15: MIGRATION_015,
    16: MIGRATION_016,
    17: MIGRATION_017,
}
