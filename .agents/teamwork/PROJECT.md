# Project: Supabase PostgreSQL + Fast Local Cache Architecture

## Architecture
- **Dual-Engine Core (`database/engine.py`)**: Detects backend via `SUPABASE_DB_URL` / `DATABASE_URL`. Provides connection pooling (`psycopg_pool.ConnectionPool`) with `sslmode=require` for PostgreSQL, or thread-local connections for SQLite. Provides `translate_query()` mapping `?` -> `%s` (while preserving literal `%%`), dialect normalization, and `get_db_cursor()` / `get_db_connection()`.
- **Database DDL (`database/pg_schema.sql`)**: PostgreSQL Schema Version 4 defining all 22 tables using `BIGINT GENERATED ALWAYS AS IDENTITY`, `DOUBLE PRECISION` for epoch timestamps, `TIMESTAMPTZ`, foreign keys with cascade rules, and indexes.
- **Fast Local Cache (`database/cache.py`)**: Authoritative in-memory cache preloaded at startup for categories, runtime settings, and 30-day delivery receipts. Eliminates remote roundtrips (<0.05ms) during scraping deduplication (`is_link_already_sent` and `is_product_delivered_to_channel`). Provides instant write-through on updates and safe reset for test isolation.
- **Data Access Integration (`database/db_manager.py`, `database/outbox.py`)**: Routes all queries through `database/engine.py`, leverages `FastCache` for instant deduplication, handles `IntegrityError` across both backends, and normalizes transactions (`BEGIN` vs `BEGIN IMMEDIATE`).
- **Distributed Advisory Lock (`runtime_lock.py`)**: Uses PostgreSQL session-level advisory locks (`SELECT pg_try_advisory_lock(0x4445414C)`) with a dedicated persistent connection in `_pg_conn` when in PostgreSQL mode, and local OS file locks when in SQLite mode.
- **Encrypted Session Sync (`secret_store.py`, `login_userbot.py`, `userbot/extrape_agent.py`)**: Exports Telethon `StringSession`, encrypts via Fernet AES-256 (`encrypt_credential`), persists into `settings` table, and restores seamlessly on other machines with diagnostic fallback.
- **Migration Utility (`scripts/migrate_to_supabase.py`)**: CLI migrating existing SQLite rows into Supabase in foreign-key topological order, using `OVERRIDING SYSTEM VALUE`, sequence adjustment (`setval`), and `--dry-run` validation.

## Feature Inventory
| # | Feature | Description | Milestone | Source |
|---|---------|-------------|-----------|--------|
| 1 | psycopg Driver Dependency | Add `psycopg[binary]>=3.1.18` to `requirements.txt` | M1 | Implementation Plan Task 1 |
| 2 | PostgreSQL Schema DDL | Define all 22 tables at Schema Version 4 in `database/pg_schema.sql` with identity keys, constraints, and indexes | M1 | Implementation Plan Task 1 |
| 3 | Schema Syntax & Coverage Tests | Automated unit tests asserting all 22 tables exist in `pg_schema.sql` | M1 | Implementation Plan Task 1 |
| 4 | Backend Detection | `is_postgres()` detecting `SUPABASE_DB_URL` / `DATABASE_URL` with SSL mode enforcement (`sslmode=require`) | M2 | Implementation Plan Task 2 |
| 5 | Query Parameter Translation | `translate_query()` translating `?` to `%s` while escaping literal `%` to `%%` | M2 | Implementation Plan Task 2 |
| 6 | Database Connection & Cursor Helpers | `get_db_connection()` and `get_db_cursor()` context managers with connection pooling and retry | M2 | Implementation Plan Task 2 |
| 7 | In-Memory Fast Cache | Thread-safe `FastCache` in `database/cache.py` caching categories, settings, and 30-day receipts | M3 | Implementation Plan Task 3 |
| 8 | Sub-Millisecond Deduplication | `is_delivered()` and `record_delivery()` in `FastCache` resolving deduplication with 0 network calls | M3 | Implementation Plan Task 3 |
| 9 | Cache Preloading & Write-Through | `prime_deduplication()`, `set_categories()`, `invalidate_categories()` with test isolation | M3 | Implementation Plan Task 3 |
| 10 | DB Manager Adapter Integration | Refactor `database/db_manager.py` `_get_connection()` to route via `database/engine.py` | M4 | Implementation Plan Task 4 |
| 11 | DB Manager Deduplication Caching | Connect `is_link_already_sent()` and `is_product_delivered_to_channel()` to `FastCache` | M4 | Implementation Plan Task 4 |
| 12 | Outbox Engine & Cache Integration | Update `database/outbox.py` to route queries via engine adapter and record deliveries in fast cache | M4 | Implementation Plan Task 4 |
| 13 | Distributed Advisory Lock | `WorkerLock.acquire()` using `pg_try_advisory_lock(0x4445414C)` on PostgreSQL with persistent connection | M5 | Implementation Plan Task 5 |
| 14 | Local File Lock Fallback | `WorkerLock` preserving OS file locking when running on SQLite | M5 | Implementation Plan Task 5 |
| 15 | Secret Store Credential Aliases | Add `encrypt_credential` and `decrypt_credential` aliases in `secret_store.py` | M6 | Implementation Plan Task 6 |
| 16 | Telethon StringSession Cloud Save | `save_string_session()` saving Fernet-encrypted StringSession to `settings` in `login_userbot.py` | M6 | Implementation Plan Task 6 |
| 17 | Telethon StringSession Cloud Restore | `load_string_session()` in `userbot/extrape_agent.py` restoring session with graceful fallback | M6 | Implementation Plan Task 6 |
| 18 | Migration Foreign-Key Order | Topological migration order respecting dependencies across all 22 tables | M7 | Implementation Plan Task 7 |
| 19 | Migration CLI Tool | `scripts/migrate_to_supabase.py` with batch copy, sequence reset, and `--dry-run` | M7 | Implementation Plan Task 7 |
| 20 | Full System Regression Verification | 100% pass on all 393 existing tests on SQLite + startup test | M8 | Implementation Plan Task 8 |

## Milestones
| # | Name | Scope | Dependencies | Status |
|---|------|-------|-------------|--------|
| M1 | PostgreSQL Driver and Schema DDL | `requirements.txt`, `database/pg_schema.sql`, `tests/test_pg_schema.py` | none | DONE |
| M2 | Database Engine & Query Translator | `database/engine.py`, `tests/test_database_engine.py` | M1 | DONE |
| M3 | Fast In-Memory Cache | `database/cache.py`, `tests/test_fast_cache.py` | M2 | DONE |
| M4 | DB Manager & Outbox Integration | `database/db_manager.py`, `database/outbox.py`, tests | M2, M3 | IN_PROGRESS |
| M5 | Distributed Advisory Lock | `runtime_lock.py`, `tests/test_advisory_lock.py` | M2 | PLANNED |
| M6 | Telethon StringSession Sync | `secret_store.py`, `login_userbot.py`, `userbot/extrape_agent.py`, `tests/test_string_session_sync.py` | M4 | PLANNED |
| M7 | SQLite to Supabase Migration Utility | `scripts/migrate_to_supabase.py`, `tests/test_migrate_to_supabase.py` | M1, M2 | PLANNED |
| M8 | Full Test & Regression Verification | Full test suite (393+ tests), startup validation | M1-M7 | PLANNED |

## Interface Contracts

### `database/engine.py` (M2) ↔ Application / Callers
- `is_postgres() -> bool`: Returns True if `SUPABASE_DB_URL` or `DATABASE_URL` is set, False otherwise.
- `translate_query(sql: str, backend: str = "postgres") -> str`: Converts `?` to `%s` for postgres, handles literal `%` escaping, and normalizes dialect differences.
- `get_db_connection()`: Context manager or function returning a pooled/thread-local connection. PostgreSQL enforces `sslmode=require`.
- `get_db_cursor()`: Context manager yielding an active database cursor and committing or rolling back cleanly.

### `database/cache.py` (M3) ↔ `database/db_manager.py` / `database/outbox.py`
- `FastCache.prime_deduplication(receipt_map: Dict[str, Set[str]])`: Preloads 30-day receipt mappings (`product_key -> Set[channel_id]`).
- `FastCache.is_delivered(product_key: str, channel_id: str) -> bool`: O(1) in-memory check. Returns False immediately if miss.
- `FastCache.record_delivery(product_key: str, channel_id: str)`: Updates local set in-memory immediately upon write.
- `FastCache.set_categories(categories: List[Dict])` / `invalidate_categories()`: Manages cached categories.
- `FastCache.reset()`: Resets all cache structures for test isolation.

### `runtime_lock.py` (M5) ↔ `database/engine.py`
- `WorkerLock.acquire() -> bool`: When `is_postgres()`, allocates dedicated `self._pg_conn` and executes `SELECT pg_try_advisory_lock(0x4445414C)`. If False, raises `WorkerAlreadyRunningError`. When not postgres, uses existing OS file lock.
- `WorkerLock.release()`: Executes `SELECT pg_advisory_unlock(0x4445414C)` on `self._pg_conn`, closes `self._pg_conn`, and resets state.

### `secret_store.py` (M6) ↔ `login_userbot.py` / `userbot/extrape_agent.py`
- `encrypt_credential(val: str) -> str`: Alias for `encrypt_secret(val)` returning Fernet ciphertext.
- `decrypt_credential(val: str) -> str`: Alias for `decrypt_secret(val)` returning plaintext.
- `save_string_session(session_token: str)`: Encrypts and writes to `settings` with key `'telethon_string_session'`.
- `load_string_session() -> Optional[str]`: Reads from `settings`, decrypts with error handling, returning session string or `None`.

### `scripts/migrate_to_supabase.py` (M7)
- `get_migration_table_order() -> List[str]`: Returns 22-element topological order.
- `migrate(sqlite_path: str, target_url: str, dry_run: bool = False)`: Executes table copy in order.

## Code Layout
- `requirements.txt`: Root dependencies file.
- `database/pg_schema.sql`: PostgreSQL DDL script at Schema Version 4.
- `database/engine.py`: Dual-engine database adapter, pooling, and query translator.
- `database/cache.py`: Authoritative in-memory cache for fast deduplication, categories, and settings.
- `database/db_manager.py`: Core database operations adapted for dual-engine and caching.
- `database/outbox.py`: Outbox queue operations adapted for dual-engine and caching.
- `runtime_lock.py`: Worker process exclusivity via PostgreSQL advisory lock and local file lock.
- `secret_store.py`: Fernet AES-256 encryption helpers and aliases.
- `login_userbot.py`: Userbot interactive login with StringSession cloud sync.
- `userbot/extrape_agent.py`: Userbot execution with StringSession restoration and fallback.
- `scripts/migrate_to_supabase.py`: SQLite to Supabase migration CLI.
- `tests/test_pg_schema.py`: Schema validation tests.
- `tests/test_database_engine.py`: Engine and query translation tests.
- `tests/test_fast_cache.py`: Fast cache unit tests.
- `tests/test_advisory_lock.py`: Distributed advisory lock tests.
- `tests/test_string_session_sync.py`: StringSession encryption and sync tests.
- `tests/test_migrate_to_supabase.py`: Migration utility order and execution tests.
