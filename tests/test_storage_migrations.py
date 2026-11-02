"""Tests for Task 1: storage migrations, schema versioning, and worker process lock."""

import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from database import db_manager


def test_schema_migrations_apply_and_are_idempotent(tmp_path, monkeypatch):
    """Running migrations once or multiple times leaves schema valid and at latest version."""
    from database import migrations

    db_file = tmp_path / "migration_test.db"
    monkeypatch.setattr(db_manager, "DB_PATH", str(db_file))

    # Run migration first time
    v1 = migrations.run_migrations(db_file)
    assert v1 >= 1

    # Verify new tables exist
    conn = sqlite3.connect(str(db_file))
    cur = conn.cursor()
    tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    required_tables = {
        "schema_version",
        "jobs",
        "job_channels",
        "delivery_receipts",
        "credential_checks",
        "runtime_state",
        "audit_events",
    }
    assert required_tables.issubset(tables)

    # Check schema_version table has recorded migration
    cur.execute("SELECT MAX(version) FROM schema_version")
    max_ver = cur.fetchone()[0]
    assert max_ver == v1
    conn.close()

    # Run migration a second time - must be idempotent and succeed without errors
    v2 = migrations.run_migrations(db_file)
    assert v2 == v1


def test_legacy_history_migrates_to_delivery_receipts(tmp_path, monkeypatch):
    """Existing channel_deliveries rows are migrated into delivery_receipts as legacy evidence."""
    from database import migrations

    db_file = tmp_path / "legacy_test.db"
    monkeypatch.setattr(db_manager, "DB_PATH", str(db_file))

    conn = sqlite3.connect(str(db_file))
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE channel_deliveries (
            original_link TEXT NOT NULL,
            channel_id TEXT NOT NULL,
            delivered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (original_link, channel_id)
        )
    """)
    cur.execute(
        "INSERT INTO channel_deliveries (original_link, channel_id) VALUES (?, ?)",
        ("https://flipkart.com/item1?pid=ITEM1", "-100123456789")
    )
    conn.commit()
    conn.close()

    # Run migration
    migrations.run_migrations(db_file)

    conn = sqlite3.connect(str(db_file))
    cur = conn.cursor()
    cur.execute("SELECT product_key, channel_id, evidence_kind FROM delivery_receipts")
    receipts = cur.fetchall()
    conn.close()

    assert len(receipts) == 1
    assert receipts[0][1] == "-100123456789"
    assert receipts[0][2] == "legacy"


def test_first_migration_initializes_bot_status_paused(tmp_path, monkeypatch):
    """A fresh database migration starts with bot_status PAUSED for operator safety."""
    from database import migrations

    db_file = tmp_path / "paused_test.db"
    monkeypatch.setattr(db_manager, "DB_PATH", str(db_file))

    migrations.run_migrations(db_file)

    conn = sqlite3.connect(str(db_file))
    cur = conn.cursor()
    cur.execute("SELECT value FROM settings WHERE key = 'bot_status'")
    row = cur.fetchone()
    conn.close()

    assert row is not None
    assert row[0] == "PAUSED"


def test_worker_lock_exclusive_ownership(tmp_path):
    """Only one worker can hold the exclusive runtime lock at a time."""
    from runtime_lock import WorkerAlreadyRunningError, WorkerLock

    lock_dir = tmp_path / "locks"
    lock1 = WorkerLock(lock_dir)
    assert lock1.acquire() is True

    # Second lock attempt in same/another instance must fail
    lock2 = WorkerLock(lock_dir)
    with pytest.raises(WorkerAlreadyRunningError):
        lock2.acquire()

    # Release lock1, then lock2 can acquire
    lock1.release()
    assert lock2.acquire() is True
    lock2.release()


def test_worker_lock_context_manager(tmp_path):
    """WorkerLock can be used cleanly as a context manager."""
    from runtime_lock import WorkerLock

    lock_dir = tmp_path / "locks"
    with WorkerLock(lock_dir) as acquired:
        assert acquired is True
        # Lockfile exists
        assert (lock_dir / "deal_hunter_worker.lock").exists()

    # Once exited, acquiring again succeeds
    with WorkerLock(lock_dir) as acquired:
        assert acquired is True
