"""Transactional schema migrations and version management for Deal Hunter Bot."""

import json
import logging
import sqlite3
import time
from pathlib import Path

logger = logging.getLogger(__name__)

CURRENT_SCHEMA_VERSION = 4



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


def _migrate_v3_category_tree(conn: sqlite3.Connection):
    """Add dynamic category tree columns, query variants, sibling state, and search tasks."""
    cur = conn.cursor()

    # 1. Ensure categories table exists (in case running directly on empty DB)
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='categories'")
    if not cur.fetchone():
        cur.execute("""
            CREATE TABLE categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                keywords TEXT,
                min_discount INTEGER DEFAULT 20,
                priority TEXT DEFAULT 'MEDIUM',
                post_format TEXT DEFAULT 'default',
                parent_id INTEGER DEFAULT NULL REFERENCES categories(id) ON DELETE CASCADE,
                enabled INTEGER NOT NULL DEFAULT 1,
                children_enabled INTEGER NOT NULL DEFAULT 1,
                priority_weight INTEGER DEFAULT NULL,
                search_role TEXT NOT NULL DEFAULT 'group',
                search_text TEXT DEFAULT '',
                aliases TEXT DEFAULT '[]',
                query_mode TEXT NOT NULL DEFAULT 'compose',
                quality_priority_weight INTEGER NOT NULL DEFAULT 2,
                post_format_mode TEXT NOT NULL DEFAULT 'inherit'
            )
        """)

    # 2. Add columns if migrating from v1/v2 categories table
    cur.execute("PRAGMA table_info(categories)")
    cols = {row[1] for row in cur.fetchall()}

    new_cols = [
        ("parent_id", "INTEGER DEFAULT NULL REFERENCES categories(id) ON DELETE CASCADE"),
        ("enabled", "INTEGER NOT NULL DEFAULT 1"),
        ("children_enabled", "INTEGER NOT NULL DEFAULT 1"),
        ("priority_weight", "INTEGER DEFAULT NULL"),
        ("search_role", "TEXT NOT NULL DEFAULT 'group'"),
        ("search_text", "TEXT DEFAULT ''"),
        ("aliases", "TEXT DEFAULT '[]'"),
        ("query_mode", "TEXT NOT NULL DEFAULT 'compose'"),
        ("quality_priority_weight", "INTEGER NOT NULL DEFAULT 2"),
        ("post_format_mode", "TEXT NOT NULL DEFAULT 'inherit'"),
    ]
    for col_name, col_def in new_cols:
        if col_name not in cols:
            cur.execute(f"ALTER TABLE categories ADD COLUMN {col_name} {col_def}")

    # 3. Add indexes on categories
    cur.execute("CREATE INDEX IF NOT EXISTS idx_categories_parent ON categories(parent_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_categories_enabled ON categories(enabled)")

    # 4. Create category_query_variants table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS category_query_variants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
            query_text TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at REAL NOT NULL
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_cat_variants_cat ON category_query_variants(category_id)")

    # 5. Create category_sibling_state
    cur.execute("""
        CREATE TABLE IF NOT EXISTS category_sibling_state (
            category_id INTEGER PRIMARY KEY REFERENCES categories(id) ON DELETE CASCADE,
            parent_id INTEGER,
            credit REAL NOT NULL DEFAULT 0.0,
            tie_order INTEGER NOT NULL DEFAULT 0,
            last_selected_at REAL DEFAULT 0.0
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_sibling_state_parent ON category_sibling_state(parent_id)")

    # 6. Create category_attempt_state
    cur.execute("""
        CREATE TABLE IF NOT EXISTS category_attempt_state (
            category_id INTEGER PRIMARY KEY REFERENCES categories(id) ON DELETE CASCADE,
            last_attempt_at REAL DEFAULT 0.0,
            attempt_count INTEGER NOT NULL DEFAULT 0,
            success_count INTEGER NOT NULL DEFAULT 0,
            consecutive_failures INTEGER NOT NULL DEFAULT 0,
            cooldown_until REAL NOT NULL DEFAULT 0.0
        )
    """)

    # 7. Create search_tasks
    cur.execute("""
        CREATE TABLE IF NOT EXISTS search_tasks (
            id TEXT PRIMARY KEY,
            query TEXT NOT NULL,
            normalized_query TEXT NOT NULL,
            contributor_ids TEXT NOT NULL,
            selected_owner_id INTEGER NOT NULL,
            reason TEXT NOT NULL,
            tree_revision INTEGER NOT NULL,
            state TEXT NOT NULL,
            created_at REAL NOT NULL,
            attempt_count INTEGER NOT NULL DEFAULT 0,
            next_attempt_at REAL NOT NULL,
            last_error TEXT,
            result_payload TEXT
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_search_tasks_state_next ON search_tasks(state, next_attempt_at)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_search_tasks_norm_query ON search_tasks(normalized_query)")

    # 8. Create tree_metadata for revision tracking
    cur.execute("""
        CREATE TABLE IF NOT EXISTS tree_metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at REAL NOT NULL
        )
    """)
    cur.execute(
        "INSERT OR IGNORE INTO tree_metadata (key, value, updated_at) VALUES ('revision', '1', ?)",
        (time.time(),)
    )

    # 9. Migrate existing rows:
    # Existing categories become roots in exact-query mode with split variants.
    # HIGH/MEDIUM/LOW search weights become 80/40/20.
    # Historical quality priority preserved (4/2/1).
    cur.execute("SELECT id, name, keywords, priority, post_format, priority_weight, query_mode FROM categories")
    rows = cur.fetchall()
    now = time.time()
    for row in rows:
        cat_id, name, keywords_str, old_prio, post_fmt, prio_weight, q_mode = row
        updates = []
        params = []

        if prio_weight is None:
            norm_old = (old_prio or "").strip().upper()
            if norm_old == "HIGH":
                updates.append("priority_weight = ?")
                params.append(80)
                updates.append("quality_priority_weight = ?")
                params.append(4)
            elif norm_old == "LOW":
                updates.append("priority_weight = ?")
                params.append(20)
                updates.append("quality_priority_weight = ?")
                params.append(1)
            else:
                updates.append("priority_weight = ?")
                params.append(40)
                updates.append("quality_priority_weight = ?")
                params.append(2)

        if q_mode == 'compose' and keywords_str:
            updates.append("query_mode = 'exact'")

        fmt_str = (post_fmt or "").strip().lower()
        if fmt_str in ("hot_deal", "mega_loot"):
            updates.append("post_format_mode = 'explicit'")
        else:
            updates.append("post_format_mode = 'default'")

        if updates:
            sql = f"UPDATE categories SET {', '.join(updates)} WHERE id = ?"
            params.append(cat_id)
            cur.execute(sql, params)

        if keywords_str:
            cur.execute("SELECT query_text FROM category_query_variants WHERE category_id = ?", (cat_id,))
            existing_vars = {r[0].strip().lower() for r in cur.fetchall()}

            raw_kw_list = [k.strip() for k in keywords_str.split(",") if k.strip()]
            seen = set()
            for kw in raw_kw_list:
                kw_norm = kw.lower()
                if kw_norm not in seen and kw_norm not in existing_vars:
                    seen.add(kw_norm)
                    cur.execute("""
                        INSERT INTO category_query_variants (category_id, query_text, enabled, created_at)
                        VALUES (?, ?, 1, ?)
                    """, (cat_id, kw, now))

    # 10. Create publication_claims table for durable atomic per-product/per-channel claims
    cur.execute("""
        CREATE TABLE IF NOT EXISTS publication_claims (
            product_key TEXT NOT NULL,
            channel_id TEXT NOT NULL,
            job_id TEXT NOT NULL,
            state TEXT NOT NULL,
            claimed_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            last_error TEXT,
            PRIMARY KEY (product_key, channel_id)
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_claims_job ON publication_claims(job_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_claims_state ON publication_claims(state)")

    cur.execute("""
        INSERT OR IGNORE INTO schema_version (version, description)
        VALUES (3, 'Dynamic Category Tree, Query Variants, Search Tasks, Scheduling & Canonical Claims')
    """)


def _migrate_v4_search_execution(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS search_target_state (
        target_key TEXT PRIMARY KEY, last_attempt_at REAL NOT NULL DEFAULT 0,
        last_success_at REAL NOT NULL DEFAULT 0)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS search_task_context (
        task_id TEXT PRIMARY KEY REFERENCES search_tasks(id) ON DELETE CASCADE,
        payload TEXT NOT NULL)''')
    conn.execute("INSERT OR IGNORE INTO schema_version(version,description) VALUES(4,'Per-variant attempts and durable execution context')")


def run_migrations(db_path: Path | str) -> int:
    """Execute all pending migrations inside atomic transactions."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(path), timeout=30)
    conn.isolation_level = None  # Full transactional control over SQLite DDL and DML
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")

        current = get_current_version(conn)

        if current < 1:
            conn.execute("BEGIN IMMEDIATE")
            try:
                _migrate_v1_baseline(conn)
                conn.execute("COMMIT")
                current = 1
                logger.info("Migrated schema to version 1 (baseline)")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        if current < 2:
            conn.execute("BEGIN IMMEDIATE")
            try:
                _migrate_v2_durable_outbox(conn)
                conn.execute("COMMIT")
                current = 2
                logger.info("Migrated schema to version 2 (durable outbox)")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        if current < 3:
            conn.execute("BEGIN IMMEDIATE")
            try:
                _migrate_v3_category_tree(conn)
                conn.execute("COMMIT")
                current = 3
                logger.info("Migrated schema to version 3 (dynamic category tree & tasks)")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        if current < 4:
            conn.execute('BEGIN IMMEDIATE')
            try:
                _migrate_v4_search_execution(conn)
                conn.execute('COMMIT')
                current = 4
            except Exception:
                conn.execute('ROLLBACK')
                raise
        return current
    finally:
        conn.close()
