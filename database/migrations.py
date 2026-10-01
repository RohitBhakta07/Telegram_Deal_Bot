"""Transactional schema migrations and version management for Deal Hunter Bot."""

import json
import logging
import sqlite3
import time
from pathlib import Path

logger = logging.getLogger(__name__)

CURRENT_SCHEMA_VERSION = 2


def get_current_version(conn: sqlite3.Connection) -> int:
    """Return current schema version or 0 if unversioned."""
    cur = conn.cursor()
    cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'"
    )
    if not cur.fetchone():
        return 0
    cur.execute("SELECT MAX(version) FROM schema_version")
    row = cur.fetchone()
    return row[0] if (row and row[0] is not None) else 0


def get_schema_version(db_path: Path | str | None = None) -> int:
    """Return schema version of database at path or default centralized path."""
    if db_path is None:
        try:
            from database import db_manager
            db_path = getattr(db_manager, "DB_PATH", None)
        except Exception:
            db_path = None
        if not db_path:
            from runtime_env import database_path
            db_path = database_path()
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
    try:
        return get_current_version(conn)
    finally:
        conn.close()


def _migrate_v1_baseline(conn: sqlite3.Connection):
    """Ensure baseline legacy tables exist."""
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS schema_version (
            version INTEGER PRIMARY KEY,
            applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            description TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS sent_deals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            original_link TEXT UNIQUE,
            affiliate_link TEXT,
            category TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
            product_image TEXT DEFAULT '',
            post_type TEXT DEFAULT 'normal'
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS channels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            channel_id TEXT UNIQUE,
            channel_name TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            keywords TEXT,
            min_discount INTEGER,
            priority TEXT DEFAULT 'MEDIUM',
            post_format TEXT DEFAULT 'default'
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS flash_keywords (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            keyword TEXT NOT NULL,
            min_discount INTEGER NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS admin_users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE,
            password_hash TEXT,
            role TEXT DEFAULT 'admin'
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS channel_deliveries (
            original_link TEXT NOT NULL,
            channel_id TEXT NOT NULL,
            delivered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (original_link, channel_id)
        )
    """)
    cur.execute("""
        INSERT OR IGNORE INTO schema_version (version, description)
        VALUES (1, 'Baseline legacy tables')
    """)


def _migrate_v2_durable_outbox(conn: sqlite3.Connection):
    """Add durable outbox jobs, per-channel status, receipts, and audit log."""
    cur = conn.cursor()

    # 1. Durable jobs table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            product_key TEXT NOT NULL,
            original_url TEXT NOT NULL,
            kind TEXT NOT NULL,
            priority INTEGER NOT NULL,
            payload TEXT NOT NULL,
            state TEXT NOT NULL,
            created_at REAL NOT NULL,
            verified_at REAL NOT NULL,
            expires_at REAL NOT NULL,
            next_attempt_at REAL NOT NULL,
            attempt_count INTEGER DEFAULT 0,
            last_error_code TEXT
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_jobs_state_prio_next ON jobs(state, priority, next_attempt_at)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_jobs_product_key ON jobs(product_key)")

    # 2. Per-channel delivery targets for jobs
    cur.execute("""
        CREATE TABLE IF NOT EXISTS job_channels (
            job_id TEXT NOT NULL,
            channel_id TEXT NOT NULL,
            state TEXT NOT NULL,
            attempt_count INTEGER DEFAULT 0,
            attempted_at REAL,
            next_attempt_at REAL,
            last_error TEXT,
            message_ids TEXT,
            media_group_id TEXT,
            PRIMARY KEY (job_id, channel_id),
            FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
        )
    """)

    # 3. Permanent delivery receipts for deduplication
    cur.execute("""
        CREATE TABLE IF NOT EXISTS delivery_receipts (
            product_key TEXT NOT NULL,
            channel_id TEXT NOT NULL,
            job_id TEXT,
            delivered_at REAL NOT NULL,
            message_ids TEXT,
            media_group_id TEXT,
            evidence_kind TEXT NOT NULL,
            PRIMARY KEY (product_key, channel_id)
        )
    """)

    # 4. Credential checks tracking
    cur.execute("""
        CREATE TABLE IF NOT EXISTS credential_checks (
            credential_key TEXT PRIMARY KEY,
            version INTEGER NOT NULL DEFAULT 1,
            state TEXT NOT NULL,
            checked_at REAL NOT NULL,
            sanitized_code TEXT
        )
    """)

    # 5. Runtime progress & heartbeat state
    cur.execute("""
        CREATE TABLE IF NOT EXISTS runtime_state (
            key TEXT PRIMARY KEY,
            value TEXT,
            updated_at REAL NOT NULL
        )
    """)

    # 6. Audit log for operator actions and ambiguous delivery resolutions
    cur.execute("""
        CREATE TABLE IF NOT EXISTS audit_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp REAL NOT NULL,
            admin_identity TEXT NOT NULL,
            action TEXT NOT NULL,
            entity_id TEXT,
            sanitized_reason TEXT
        )
    """)

    # 7. Migrate legacy channel_deliveries into delivery_receipts
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='channel_deliveries'")
    if cur.fetchone():
        cur.execute("SELECT original_link, channel_id, delivered_at FROM channel_deliveries")
        legacy_rows = cur.fetchall()
        for link, ch_id, d_at in legacy_rows:
            # Normalize product_key roughly to link for legacy
            cur.execute("""
                INSERT OR IGNORE INTO delivery_receipts
                (product_key, channel_id, delivered_at, evidence_kind)
                VALUES (?, ?, ?, 'legacy')
            """, (link, str(ch_id), time.time()))

    # 8. Ensure bot_status defaults to PAUSED for operator safety if not set
    cur.execute("SELECT value FROM settings WHERE key = 'bot_status'")
    if not cur.fetchone():
        cur.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('bot_status', 'PAUSED')")

    cur.execute("""
        INSERT OR IGNORE INTO schema_version (version, description)
        VALUES (2, 'Durable outbox jobs, per-channel status, receipts, and audit log')
    """)


def run_migrations(db_path: Path | str) -> int:
    """Execute all pending migrations inside atomic transactions."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(path), timeout=30)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")

        current = get_current_version(conn)

        if current < 1:
            with conn:
                _migrate_v1_baseline(conn)
            current = 1
            logger.info("Migrated schema to version 1 (baseline)")

        if current < 2:
            with conn:
                _migrate_v2_durable_outbox(conn)
            current = 2
            logger.info("Migrated schema to version 2 (durable outbox)")

        return current
    finally:
        conn.close()
