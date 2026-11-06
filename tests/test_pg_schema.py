"""Unit tests verifying the PostgreSQL DDL schema definition (database/pg_schema.sql)."""

import re
from pathlib import Path
import pytest

SCHEMA_PATH = Path("database/pg_schema.sql")

EXPECTED_TABLES = [
    "admin_users",
    "settings",
    "channels",
    "categories",
    "flash_keywords",
    "sent_deals",
    "channel_deliveries",
    "jobs",
    "job_channels",
    "delivery_receipts",
    "credential_checks",
    "runtime_state",
    "audit_events",
    "category_query_variants",
    "category_sibling_state",
    "category_attempt_state",
    "search_tasks",
    "tree_metadata",
    "publication_claims",
    "search_target_state",
    "search_task_context",
    "schema_version",
]


def _read_schema() -> str:
    assert SCHEMA_PATH.is_file(), f"Expected schema file at {SCHEMA_PATH}"
    return SCHEMA_PATH.read_text(encoding="utf-8")


def _extract_table_blocks(content: str) -> dict[str, str]:
    """Parse CREATE TABLE IF NOT EXISTS <table> (...) statements into a map of table_name -> body."""
    pattern = re.compile(
        r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([a-zA-Z0-9_]+)\s*\((.*?)\);",
        re.DOTALL | re.IGNORECASE,
    )
    matches = pattern.findall(content)
    return {tbl_name.lower(): body for tbl_name, body in matches}


def test_psycopg_driver_installed_and_version():
    """Verify psycopg v3 is installed and version is >= 3.1.18."""
    import psycopg
    from packaging.version import parse as parse_version

    ver = parse_version(psycopg.__version__)
    assert ver >= parse_version("3.1.18"), f"psycopg version {psycopg.__version__} < 3.1.18"


def test_pg_schema_file_exists_and_covers_all_tables():
    """Verify file exists and defines all 22 tables (exact signature from implementation plan)."""
    schema_path = Path("database/pg_schema.sql")
    assert schema_path.is_file()
    content = schema_path.read_text(encoding="utf-8")
    expected_tables = [
        "admin_users", "settings", "channels", "categories", "flash_keywords",
        "sent_deals", "channel_deliveries", "jobs", "job_channels",
        "delivery_receipts", "credential_checks", "runtime_state", "audit_events",
        "category_query_variants", "category_sibling_state", "category_attempt_state",
        "search_tasks", "tree_metadata", "publication_claims", "search_target_state",
        "search_task_context", "schema_version"
    ]
    for table in expected_tables:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in content


def test_pg_schema_file_exists():
    """Verify database/pg_schema.sql exists and is non-empty."""
    assert SCHEMA_PATH.is_file(), "database/pg_schema.sql must exist"
    content = _read_schema()
    assert len(content.strip()) > 0, "database/pg_schema.sql must not be empty"


def test_pg_schema_defines_all_22_tables():
    """Verify all 22 required tables are defined with CREATE TABLE IF NOT EXISTS."""
    content = _read_schema()
    table_blocks = _extract_table_blocks(content)

    assert len(EXPECTED_TABLES) == 22, "Specification must mandate exactly 22 tables"
    for table in EXPECTED_TABLES:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in content, (
            f"Table {table} missing CREATE TABLE IF NOT EXISTS statement in schema"
        )
        assert table in table_blocks, f"Failed to parse table block for {table}"


def test_pg_schema_defines_all_table_columns():
    """Verify each table contains all columns defined in the specification."""
    content = _read_schema()
    table_blocks = _extract_table_blocks(content)

    expected_table_columns = {
        "schema_version": ["version", "applied_at", "description"],
        "admin_users": ["id", "username", "password_hash", "role"],
        "settings": ["key", "value"],
        "channels": ["id", "channel_id", "channel_name"],
        "flash_keywords": ["id", "keyword", "min_discount"],
        "sent_deals": ["id", "title", "original_link", "affiliate_link", "category", "timestamp", "product_image", "post_type"],
        "channel_deliveries": ["original_link", "channel_id", "delivered_at"],
        "jobs": ["id", "product_key", "original_url", "kind", "priority", "payload", "state", "created_at", "verified_at", "expires_at", "next_attempt_at", "attempt_count", "last_error_code"],
        "job_channels": ["job_id", "channel_id", "state", "attempt_count", "attempted_at", "next_attempt_at", "last_error", "message_ids", "media_group_id"],
        "delivery_receipts": ["product_key", "channel_id", "job_id", "delivered_at", "message_ids", "media_group_id", "evidence_kind"],
        "credential_checks": ["credential_key", "version", "state", "checked_at", "sanitized_code"],
        "runtime_state": ["key", "value", "updated_at"],
        "audit_events": ["id", "timestamp", "admin_identity", "action", "entity_id", "sanitized_reason"],
        "categories": ["id", "name", "keywords", "min_discount", "priority", "post_format", "parent_id", "enabled", "children_enabled", "priority_weight", "search_role", "search_text", "aliases", "query_mode", "quality_priority_weight", "post_format_mode"],
        "category_query_variants": ["id", "category_id", "query_text", "enabled", "created_at"],
        "category_sibling_state": ["category_id", "parent_id", "credit", "tie_order", "last_selected_at"],
        "category_attempt_state": ["category_id", "last_attempt_at", "attempt_count", "success_count", "consecutive_failures", "cooldown_until"],
        "search_tasks": ["id", "query", "normalized_query", "contributor_ids", "selected_owner_id", "reason", "tree_revision", "state", "created_at", "attempt_count", "next_attempt_at", "last_error", "result_payload"],
        "tree_metadata": ["key", "value", "updated_at"],
        "publication_claims": ["product_key", "channel_id", "job_id", "state", "claimed_at", "updated_at", "last_error"],
        "search_target_state": ["target_key", "last_attempt_at", "last_success_at"],
        "search_task_context": ["task_id", "payload"],
    }

    for table, columns in expected_table_columns.items():
        assert table in table_blocks, f"Missing table {table}"
        body = table_blocks[table]
        for col in columns:
            col_pattern = re.compile(rf"\b{col}\b", re.IGNORECASE)
            assert col_pattern.search(body), f"Table {table} missing column '{col}'"


def test_pg_schema_identity_primary_keys():
    """Verify auto-incrementing integer primary keys use BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY."""
    content = _read_schema()
    table_blocks = _extract_table_blocks(content)

    identity_tables = [
        "admin_users",
        "channels",
        "flash_keywords",
        "sent_deals",
        "audit_events",
        "categories",
        "category_query_variants",
    ]

    for table in identity_tables:
        body = table_blocks[table]
        # Should contain id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY
        pattern = re.compile(
            r"id\s+BIGINT\s+GENERATED\s+ALWAYS\s+AS\s+IDENTITY\s+PRIMARY\s+KEY",
            re.IGNORECASE,
        )
        assert pattern.search(body), (
            f"Table {table} must define 'id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY'"
        )


def test_pg_schema_epoch_timestamps_use_double_precision():
    """Verify epoch floating timestamps (REAL in SQLite) use DOUBLE PRECISION in PostgreSQL."""
    content = _read_schema()
    table_blocks = _extract_table_blocks(content)

    double_precision_checks = {
        "jobs": ["created_at", "verified_at", "expires_at", "next_attempt_at"],
        "job_channels": ["attempted_at", "next_attempt_at"],
        "delivery_receipts": ["delivered_at"],
        "credential_checks": ["checked_at"],
        "runtime_state": ["updated_at"],
        "audit_events": ["timestamp"],
        "category_query_variants": ["created_at"],
        "category_sibling_state": ["credit", "last_selected_at"],
        "category_attempt_state": ["last_attempt_at", "cooldown_until"],
        "search_tasks": ["created_at", "next_attempt_at"],
        "tree_metadata": ["updated_at"],
        "publication_claims": ["claimed_at", "updated_at"],
        "search_target_state": ["last_attempt_at", "last_success_at"],
    }

    for table, columns in double_precision_checks.items():
        body = table_blocks[table]
        for col in columns:
            pattern = re.compile(
                rf"\b{col}\b\s+DOUBLE\s+PRECISION",
                re.IGNORECASE,
            )
            assert pattern.search(body), (
                f"Column {table}.{col} must be defined as DOUBLE PRECISION in schema"
            )


def test_pg_schema_timestamptz_usage():
    """Verify TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP is used for standard timestamps."""
    content = _read_schema()
    table_blocks = _extract_table_blocks(content)

    timestamptz_checks = {
        "schema_version": "applied_at",
        "sent_deals": "timestamp",
        "channel_deliveries": "delivered_at",
    }

    for table, col in timestamptz_checks.items():
        body = table_blocks[table]
        pattern = re.compile(
            rf"\b{col}\b\s+TIMESTAMPTZ\s+DEFAULT\s+CURRENT_TIMESTAMP",
            re.IGNORECASE,
        )
        assert pattern.search(body), (
            f"Column {table}.{col} must be defined with TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP"
        )


def test_pg_schema_primary_key_and_unique_constraints():
    """Verify primary keys, composite PKs, and unique constraints match the survey specification."""
    content = _read_schema()
    table_blocks = _extract_table_blocks(content)

    # Composite PKs
    composite_pks = {
        "channel_deliveries": ("original_link", "channel_id"),
        "job_channels": ("job_id", "channel_id"),
        "delivery_receipts": ("product_key", "channel_id"),
        "publication_claims": ("product_key", "channel_id"),
    }
    for table, (pk1, pk2) in composite_pks.items():
        body = table_blocks[table]
        pattern = re.compile(
            rf"PRIMARY\s+KEY\s*\(\s*{pk1}\s*,\s*{pk2}\s*\)",
            re.IGNORECASE,
        )
        assert pattern.search(body), (
            f"Table {table} must define PRIMARY KEY ({pk1}, {pk2})"
        )

    # String/int primary keys
    single_pks = {
        "schema_version": "version",
        "settings": "key",
        "jobs": "id",
        "credential_checks": "credential_key",
        "runtime_state": "key",
        "category_sibling_state": "category_id",
        "category_attempt_state": "category_id",
        "search_tasks": "id",
        "tree_metadata": "key",
        "search_target_state": "target_key",
        "search_task_context": "task_id",
    }
    for table, pk in single_pks.items():
        body = table_blocks[table]
        # Can be inline `pk ... PRIMARY KEY` or table-level `PRIMARY KEY (pk)`
        inline_pattern = re.compile(rf"\b{pk}\b[^\n,]+PRIMARY\s+KEY", re.IGNORECASE)
        table_pattern = re.compile(rf"PRIMARY\s+KEY\s*\(\s*{pk}\s*\)", re.IGNORECASE)
        assert inline_pattern.search(body) or table_pattern.search(body), (
            f"Table {table} must define primary key on {pk}"
        )

    # Unique constraints
    unique_checks = {
        "admin_users": "username",
        "channels": "channel_id",
        "sent_deals": "original_link",
    }
    for table, col in unique_checks.items():
        body = table_blocks[table]
        inline_unique = re.compile(rf"\b{col}\b[^\n,]+UNIQUE", re.IGNORECASE)
        table_unique = re.compile(rf"UNIQUE\s*\(\s*{col}\s*\)", re.IGNORECASE)
        assert inline_unique.search(body) or table_unique.search(body), (
            f"Table {table} must enforce UNIQUE on {col}"
        )


def test_pg_schema_foreign_keys_and_cascades():
    """Verify foreign key references and ON DELETE CASCADE constraints."""
    content = _read_schema()
    table_blocks = _extract_table_blocks(content)

    fk_checks = [
        ("job_channels", r"FOREIGN\s+KEY\s*\(job_id\)\s+REFERENCES\s+jobs\s*\(\s*id\s*\)\s+ON\s+DELETE\s+CASCADE"),
        ("categories", r"REFERENCES\s+categories\s*\(\s*id\s*\)\s+ON\s+DELETE\s+CASCADE"),
        ("category_query_variants", r"REFERENCES\s+categories\s*\(\s*id\s*\)\s+ON\s+DELETE\s+CASCADE"),
        ("category_sibling_state", r"REFERENCES\s+categories\s*\(\s*id\s*\)\s+ON\s+DELETE\s+CASCADE"),
        ("category_attempt_state", r"REFERENCES\s+categories\s*\(\s*id\s*\)\s+ON\s+DELETE\s+CASCADE"),
        ("search_task_context", r"REFERENCES\s+search_tasks\s*\(\s*id\s*\)\s+ON\s+DELETE\s+CASCADE"),
    ]

    for table, pattern_str in fk_checks:
        body = table_blocks[table]
        pattern = re.compile(pattern_str, re.IGNORECASE)
        assert pattern.search(body), (
            f"Table {table} missing expected foreign key constraint: {pattern_str}"
        )


def test_pg_schema_indexes():
    """Verify all performance indexes are created IF NOT EXISTS."""
    content = _read_schema()
    expected_indexes = [
        "idx_settings_key",
        "idx_sent_deals_link",
        "idx_sent_deals_timestamp",
        "idx_jobs_state_prio_next",
        "idx_jobs_product_key",
        "idx_delivery_receipts_delivered_at",
        "idx_delivery_receipts_channel",
        "idx_categories_parent",
        "idx_categories_enabled",
        "idx_cat_variants_cat",
        "idx_sibling_state_parent",
        "idx_search_tasks_state_next",
        "idx_search_tasks_norm_query",
        "idx_claims_job",
        "idx_claims_state",
    ]

    for idx in expected_indexes:
        pattern = re.compile(
            rf"CREATE\s+INDEX\s+IF\s+NOT\s+EXISTS\s+{idx}\s+ON\s+",
            re.IGNORECASE,
        )
        assert pattern.search(content), (
            f"Index {idx} must be defined with CREATE INDEX IF NOT EXISTS"
        )


def test_pg_schema_version_seed():
    """Verify schema_version is seeded with baseline version 4."""
    content = _read_schema()
    pattern = re.compile(
        r"INSERT\s+INTO\s+schema_version\s*\([^)]*\)\s*VALUES\s*\(\s*4\s*,.*?ON\s+CONFLICT\s*\(version\)\s+DO\s+NOTHING",
        re.DOTALL | re.IGNORECASE,
    )
    assert pattern.search(content), (
        "schema_version must be seeded with version 4 ON CONFLICT (version) DO NOTHING"
    )
