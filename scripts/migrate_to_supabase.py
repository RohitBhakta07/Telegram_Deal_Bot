#!/usr/bin/env python3
"""One-Click SQLite to Supabase PostgreSQL Migration Utility.

Migrates all 22 tables from local SQLite database to Supabase PostgreSQL in
topological foreign-key order with ON CONFLICT DO NOTHING idempotency, batch
inserts, dry-run support, and sequence synchronization.
"""

from __future__ import annotations

import argparse
import logging
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database import engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("migration")

# 22 tables in foreign-key dependency order
MIGRATION_TABLE_ORDER: List[str] = [
    "schema_version",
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
]


def get_migration_table_order() -> List[str]:
    """Return the 22 tables in foreign-key dependency order."""
    return list(MIGRATION_TABLE_ORDER)


def migrate_sqlite_to_supabase(
    sqlite_path: Optional[str] = None,
    target_conn: Optional[Any] = None,
    target_url: Optional[str] = None,
    dry_run: bool = False,
    batch_size: int = 500,
) -> Dict[str, Dict[str, int]]:
    """Migrate all data from SQLite to PostgreSQL.

    Returns stats dict: {table_name: {"source_count": int, "migrated_count": int}}
    """
    resolved_sqlite = sqlite_path or engine.get_sqlite_path()
    if not os.path.exists(resolved_sqlite):
        raise FileNotFoundError(f"Source SQLite database not found at: {resolved_sqlite}")

    pg_conn = target_conn
    close_pg_at_end = False
    if pg_conn is None:
        import psycopg
        url = target_url or engine.get_postgres_url()
        if not url:
            raise ValueError("No target PostgreSQL URL provided (set SUPABASE_DB_URL or use --target-url)")
        pg_conn = psycopg.connect(engine.enforce_ssl(url))
        close_pg_at_end = True

    sqlite_conn = sqlite3.connect(resolved_sqlite)
    sqlite_conn.row_factory = sqlite3.Row
    sqlite_cur = sqlite_conn.cursor()

    stats: Dict[str, Dict[str, int]] = {}

    try:
        # Verify / apply schema on PostgreSQL if needed
        if not dry_run and hasattr(pg_conn, "cursor"):
            pg_cur = pg_conn.cursor()
            schema_path = PROJECT_ROOT / "database" / "pg_schema.sql"
            if schema_path.is_file():
                try:
                    pg_cur.execute("SELECT to_regclass('public.schema_version')")
                    res = pg_cur.fetchone()
                    if not res or res[0] is None:
                        logger.info("Applying database/pg_schema.sql to target PostgreSQL...")
                        pg_cur.execute(schema_path.read_text(encoding="utf-8"))
                        if hasattr(pg_conn, "commit"):
                            pg_conn.commit()
                except Exception as e:
                    logger.warning(f"Schema check error: {e}")

        # Iterate tables in dependency order
        for table in get_migration_table_order():
            # Check if table exists in SQLite
            sqlite_cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,))
            if not sqlite_cur.fetchone():
                logger.debug(f"Table '{table}' does not exist in source SQLite, skipping.")
                stats[table] = {"source_count": 0, "migrated_count": 0}
                continue

            # Get columns from SQLite
            sqlite_cur.execute(f"PRAGMA table_info({table})")
            columns = [row["name"] for row in sqlite_cur.fetchall()]
            if not columns:
                stats[table] = {"source_count": 0, "migrated_count": 0}
                continue

            # Query all rows from SQLite
            col_list_str = ", ".join(f'"{col}"' for col in columns)
            sqlite_cur.execute(f"SELECT {col_list_str} FROM {table}")
            rows = sqlite_cur.fetchall()
            source_count = len(rows)

            if dry_run or source_count == 0:
                stats[table] = {"source_count": source_count, "migrated_count": 0}
                logger.info(f"[{'DRY-RUN' if dry_run else 'SKIP'}] Table '{table}': {source_count} rows in source.")
                continue

            # Insert into PostgreSQL in batches
            migrated_count = 0
            pg_cur = pg_conn.cursor()
            placeholders = ", ".join(["%s"] * len(columns))
            override_clause = "OVERRIDING SYSTEM VALUE " if "id" in columns else ""
            insert_sql = (
                f'INSERT INTO "{table}" ({col_list_str}) {override_clause}VALUES ({placeholders}) '
                f'ON CONFLICT DO NOTHING'
            )

            for i in range(0, source_count, batch_size):
                batch = rows[i : i + batch_size]
                batch_tuples = [tuple(row[col] for col in columns) for row in batch]
                if hasattr(pg_cur, "executemany"):
                    pg_cur.executemany(insert_sql, batch_tuples)
                else:
                    for item in batch_tuples:
                        pg_cur.execute(insert_sql, item)
                migrated_count += len(batch)

            if hasattr(pg_conn, "commit"):
                pg_conn.commit()

            stats[table] = {"source_count": source_count, "migrated_count": migrated_count}
            logger.info(f"[MIGRATED] Table '{table}': {migrated_count}/{source_count} rows copied.")

        # Synchronize PostgreSQL identity sequences
        if not dry_run and hasattr(pg_conn, "cursor"):
            pg_cur = pg_conn.cursor()
            try:
                pg_cur.execute("""
                    SELECT c.relname AS table_name, a.attname AS column_name, s.relname AS seq_name, n.nspname AS schema_name
                    FROM pg_class s
                    JOIN pg_depend d ON d.objid = s.oid
                    JOIN pg_class c ON c.oid = d.refobjid
                    JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = d.refobjsubid
                    JOIN pg_namespace n ON n.oid = s.relnamespace
                    WHERE s.relkind = 'S' AND n.nspname = 'public';
                """)
                seq_records = pg_cur.fetchall()
            except Exception:
                seq_records = []

            for tbl, col, seq, nsp in seq_records:
                try:
                    if hasattr(pg_cur, "execute"):
                        pg_cur.execute("SAVEPOINT sp_seq;")
                        pg_cur.execute(f'SELECT coalesce(max("{col}"), 0) FROM "{tbl}";')
                        row = pg_cur.fetchone()
                        max_id = row[0] if row and row[0] is not None else 0
                        new_val = max(int(max_id), 1)
                        is_called = bool(max_id > 0)
                        pg_cur.execute(f'SELECT setval(\'"{nsp}"."{seq}"\', %s, %s);', (new_val, is_called))
                        pg_cur.execute("RELEASE SAVEPOINT sp_seq;")
                except Exception:
                    try:
                        pg_cur.execute("ROLLBACK TO SAVEPOINT sp_seq;")
                    except Exception:
                        pass
            if hasattr(pg_conn, "commit"):
                pg_conn.commit()

        return stats
    finally:
        sqlite_conn.close()
        if close_pg_at_end and pg_conn:
            try:
                pg_conn.close()
            except Exception:
                pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate local SQLite database to Supabase PostgreSQL.")
    parser.add_argument("--sqlite-path", help="Path to source SQLite database file", default=None)
    parser.add_argument("--target-url", help="Target PostgreSQL connection URL (or SUPABASE_DB_URL)", default=None)
    parser.add_argument("--dry-run", action="store_true", help="Inspect and count rows without writing to target")
    parser.add_argument("--batch-size", type=int, default=500, help="Batch insert size (default: 500)")
    args = parser.parse_args()

    # Load environment variables if present
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass

    try:
        stats = migrate_sqlite_to_supabase(
            sqlite_path=args.sqlite_path,
            target_url=args.target_url,
            dry_run=args.dry_run,
            batch_size=args.batch_size,
        )
        total_source = sum(s["source_count"] for s in stats.values())
        total_migrated = sum(s["migrated_count"] for s in stats.values())
        print("\n" + "=" * 60)
        print(f"MIGRATION COMPLETE {'(DRY RUN)' if args.dry_run else ''}")
        print("=" * 60)
        for tbl, data in stats.items():
            if data["source_count"] > 0:
                print(f"  - {tbl:<25}: {data['migrated_count']:>5} / {data['source_count']:>5} rows")
        print("-" * 60)
        print(f"Total: {total_migrated} / {total_source} rows")
        print("=" * 60)
        return 0
    except Exception as exc:
        logger.error(f"Migration failed: {exc}", exc_info=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
