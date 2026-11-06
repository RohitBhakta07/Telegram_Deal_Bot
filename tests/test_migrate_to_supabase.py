"""Tests for SQLite to Supabase migration utility."""

import sqlite3
import pytest
from pathlib import Path
from unittest.mock import MagicMock
from scripts.migrate_to_supabase import (
    get_migration_table_order,
    migrate_sqlite_to_supabase,
)


def test_migration_table_order_respects_foreign_keys():
    order = get_migration_table_order()
    assert len(order) == 22
    # Dependency constraints
    assert order.index("channels") < order.index("job_channels")
    assert order.index("jobs") < order.index("job_channels")
    assert order.index("categories") < order.index("category_query_variants")
    assert order.index("categories") < order.index("category_sibling_state")
    assert order.index("categories") < order.index("category_attempt_state")
    assert order.index("search_tasks") < order.index("search_task_context")


def test_migration_dry_run_does_not_insert(tmp_path):
    # Setup source SQLite database
    sqlite_path = tmp_path / "test_source.db"
    conn = sqlite3.connect(sqlite_path)
    cur = conn.cursor()
    cur.execute("CREATE TABLE channels (channel_id TEXT PRIMARY KEY, channel_name TEXT)")
    cur.execute("INSERT INTO channels VALUES ('@test1', 'Test Channel 1')")
    cur.execute("INSERT INTO channels VALUES ('@test2', 'Test Channel 2')")
    conn.commit()
    conn.close()

    mock_pg_conn = MagicMock()
    mock_pg_cursor = MagicMock()
    mock_pg_conn.cursor.return_value = mock_pg_cursor

    stats = migrate_sqlite_to_supabase(
        sqlite_path=str(sqlite_path),
        target_conn=mock_pg_conn,
        dry_run=True,
    )

    assert stats["channels"]["source_count"] == 2
    assert stats["channels"]["migrated_count"] == 0
    # Dry run must not execute INSERT
    for call in mock_pg_cursor.execute.call_args_list:
        assert "INSERT" not in call[0][0].upper()

