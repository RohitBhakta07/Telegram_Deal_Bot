# Supabase PostgreSQL + Fast Local Cache Architecture Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement a dual-engine database architecture supporting Supabase PostgreSQL with an authoritative in-memory fast cache, distributed advisory locking, encrypted StringSession sync, and a one-click migration utility.

**Architecture:** A unified database engine (`database/engine.py`) detects `SUPABASE_DB_URL` to route queries to Supabase via `psycopg` or falls back to local SQLite. An in-memory cache (`database/cache.py`) preloads categories and recent delivery receipts to eliminate network roundtrips during scraping. Distributed locking in `runtime_lock.py` prevents concurrent scraping across laptops, while sensitive credentials and Telegram sessions remain Fernet AES-256 encrypted.

**Tech Stack:** Python 3.11–3.15, psycopg v3 (PostgreSQL), SQLite3, Cryptography (Fernet), Telethon StringSession, Pytest.

**Spec:** `docs/superpowers/specs/2026-11-06-supabase-cache-architecture-design.md`

## Global Constraints

- Python versions supported: 3.11 through 3.15.
- Zero credential exposure: Bot Token, API ID, API Hash, ExtraPe credentials, and Telethon session strings MUST be Fernet AES-256 encrypted before writing to database.
- Database SSL: All connections to Supabase PostgreSQL MUST enforce `sslmode=require`.
- Zero scraping slowdown: Scraping duplicate checks (`is_link_already_sent` and `is_product_delivered_to_channel`) MUST be serviced in-memory without remote network roundtrips.
- Dual-engine compatibility: When `SUPABASE_DB_URL` is omitted, the entire test suite and all 393 existing tests MUST pass without regressions using local SQLite.

## Review Focus

1. **Transient Network Disconnect during PostgreSQL Query:** Connection pool must retry on broken connection or reconnect cleanly rather than crashing the worker thread.
2. **Cache Miss during Scrape Round:** Product key not in the 30-day in-memory deduplication cache must be treated as unposted immediately without a synchronous remote network call.
3. **Concurrent Multi-Laptop Start:** Starting `main.py` on Laptop B when Laptop A holds the PostgreSQL advisory lock must exit cleanly with an informative message without corrupting jobs.
4. **Telethon StringSession Decryption Failure:** If `telethon_string_session` in Supabase was encrypted with a different `ENCRYPTION_KEY`, the bot must log a clear diagnostic and fallback gracefully to `login_userbot.py` rather than crashing silently.
5. **PostgreSQL Identifier/Parameter Quoting:** Queries translated from SQLite `?` to Postgres `%s` must handle edge cases like `%` signs in `LIKE '%keyword%'` queries without syntax errors.

---

### Task 1: Add PostgreSQL Driver and Define PostgreSQL Schema

**Files:**
- Modify: `requirements.txt`
- Create: `database/pg_schema.sql`
- Test: `tests/test_pg_schema.py`

**Interfaces:**
- Produces: `database/pg_schema.sql` DDL containing all 22 tables at Schema Version 4.

- [ ] **Step 1: Write the failing test for schema syntax and table coverage**

```python
# tests/test_pg_schema.py
from pathlib import Path

def test_pg_schema_file_exists_and_covers_all_tables():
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_pg_schema.py -v`  
Expected: FAIL (file not found)

- [ ] **Step 3: Update `requirements.txt` and create `database/pg_schema.sql`**

Add `psycopg[binary]>=3.1.18` to `requirements.txt`. Install it.  
Write `database/pg_schema.sql` defining all 22 tables with proper PostgreSQL constraints, `BIGINT GENERATED ALWAYS AS IDENTITY`, indexes, and seed `schema_version = 4`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_pg_schema.py -v`  
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add requirements.txt database/pg_schema.sql tests/test_pg_schema.py
git commit -m "feat(database): add psycopg dependency and PostgreSQL schema DDL"
```

---

### Task 2: Implement Database Adapter & Query Translation Layer

**Files:**
- Create: `database/engine.py`
- Test: `tests/test_database_engine.py`

**Interfaces:**
- Consumes: `SUPABASE_DB_URL` / `DATABASE_URL` environment variables, `database/pg_schema.sql`.
- Produces: `get_db_connection()`, `get_db_cursor()`, `translate_query(sql: str, backend: str) -> str`, `is_postgres() -> bool`.

- [ ] **Step 1: Write failing tests for query translation and backend selection**

```python
# tests/test_database_engine.py
from database.engine import translate_query, is_postgres

def test_query_translation_placeholders():
    sqlite_query = "SELECT * FROM categories WHERE id = ? AND name = ?"
    pg_query = translate_query(sqlite_query, "postgres")
    assert pg_query == "SELECT * FROM categories WHERE id = %s AND name = %s"

def test_query_translation_preserves_literals():
    sql = "SELECT * FROM deals WHERE title LIKE '%%deal%%' AND discount > ?"
    pg_query = translate_query(sql, "postgres")
    assert pg_query == "SELECT * FROM deals WHERE title LIKE '%%deal%%' AND discount > %s"

def test_is_postgres_flag(monkeypatch):
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert not is_postgres()
    monkeypatch.setenv("SUPABASE_DB_URL", "postgresql://postgres:pass@localhost:5432/postgres")
    assert is_postgres()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_database_engine.py -v`  
Expected: FAIL (ModuleNotFoundError)

- [ ] **Step 3: Implement `database/engine.py`**

Implement backend detection, thread-local connection caching for SQLite and connection pooling for PostgreSQL (using `psycopg_pool.ConnectionPool`), parameter translation (`?` -> `%s`), and helper context manager `get_db_cursor()`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_database_engine.py -v`  
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add database/engine.py tests/test_database_engine.py
git commit -m "feat(database): implement unified database engine and query translator"
```

---

### Task 3: Implement Authoritative In-Memory Fast Cache

**Files:**
- Create: `database/cache.py`
- Test: `tests/test_fast_cache.py`

**Interfaces:**
- Consumes: `database/engine.py`
- Produces: `CategoryCache`, `DeduplicationCache`, `SettingsCache`, `init_fast_cache()`, `get_fast_cache()`.

- [ ] **Step 1: Write failing tests for fast cache preload, hits, and write-through**

```python
# tests/test_fast_cache.py
from database.cache import FastCache

def test_deduplication_cache_hit_and_insert():
    cache = FastCache()
    cache.prime_deduplication({"prod_123": {"chan_1"}})
    assert cache.is_delivered("prod_123", "chan_1")
    assert not cache.is_delivered("prod_123", "chan_2")
    assert not cache.is_delivered("prod_999", "chan_1")
    cache.record_delivery("prod_123", "chan_2")
    assert cache.is_delivered("prod_123", "chan_2")

def test_category_cache_write_through():
    cache = FastCache()
    cache.set_categories([{"id": 1, "name": "Mobiles", "priority": "HIGH"}])
    assert len(cache.get_categories()) == 1
    cache.invalidate_categories()
    assert cache.categories is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_fast_cache.py -v`  
Expected: FAIL (ModuleNotFoundError)

- [ ] **Step 3: Implement `database/cache.py`**

Implement thread-safe `FastCache` with `prime_deduplication()`, `is_delivered()`, `record_delivery()`, category caching with instant invalidation, and settings caching with TTL.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_fast_cache.py -v`  
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add database/cache.py tests/test_fast_cache.py
git commit -m "feat(database): implement authoritative in-memory fast cache"
```

---

### Task 4: Integrate Dual Engine and Cache into `db_manager.py` and `outbox.py`

**Files:**
- Modify: `database/db_manager.py`
- Modify: `database/outbox.py`
- Test: `tests/test_db_manager.py`
- Test: `tests/test_outbox_recovery.py`

**Interfaces:**
- Consumes: `database/engine.py`, `database/cache.py`
- Produces: Cached `is_link_already_sent()`, `is_product_delivered_to_channel()`, `get_all_categories()`, dual-engine `_get_connection()`.

- [ ] **Step 1: Write regression tests for cache integration**

Ensure `is_link_already_sent` and `is_product_delivered_to_channel` use the cache when populated, and update both cache and database on saves.

- [ ] **Step 2: Run test to verify it fails or exposes integration point**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_db_manager.py -k "test_is_link_already_sent" -v`

- [ ] **Step 3: Update `database/db_manager.py` and `database/outbox.py`**

Refactor `_get_connection()` to route via `database/engine.py`.  
Hook `is_link_already_sent()` and `is_product_delivered_to_channel()` to `FastCache.is_delivered()`.  
Hook `save_deal()`, `record_channel_delivery()`, and `complete_claim_delivered()` to `FastCache.record_delivery()`.  
Ensure category mutations call `FastCache.invalidate_categories()`.

- [ ] **Step 4: Run existing test suites to ensure 100% backward compatibility**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_db_manager.py tests/test_outbox_recovery.py -v`  
Expected: All tests PASS.

- [ ] **Step 5: Commit**

```bash
git add database/db_manager.py database/outbox.py
git commit -m "refactor(database): integrate dual-engine adapter and fast cache in db_manager and outbox"
```

---

### Task 5: Implement Distributed PostgreSQL Advisory Lock in `runtime_lock.py`

**Files:**
- Modify: `runtime_lock.py`
- Test: `tests/test_advisory_lock.py`

**Interfaces:**
- Consumes: `database/engine.py:is_postgres()`, `database/engine.py:get_db_connection()`
- Produces: `WorkerLock.acquire()` with PostgreSQL advisory lock `pg_try_advisory_lock(0x4445414C)` when Postgres is active.

- [ ] **Step 1: Write test for advisory lock acquisition and release**

```python
# tests/test_advisory_lock.py
from unittest.mock import MagicMock
from runtime_lock import WorkerLock

def test_advisory_lock_invoked_when_postgres(monkeypatch):
    monkeypatch.setattr("database.engine.is_postgres", lambda: True)
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = (True,)
    mock_conn.cursor.return_value = mock_cursor
    monkeypatch.setattr("database.engine.get_db_connection", lambda: mock_conn)

    lock = WorkerLock()
    assert lock.acquire()
    mock_cursor.execute.assert_called_with("SELECT pg_try_advisory_lock(%s)", (0x4445414C,))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_advisory_lock.py -v`  
Expected: FAIL

- [ ] **Step 3: Implement distributed advisory lock in `runtime_lock.py`**

In `WorkerLock.acquire()`: if `is_postgres()`, execute `SELECT pg_try_advisory_lock(...)`. If False, raise `WorkerAlreadyRunningError("Another worker instance holds the database advisory lock")`. On `release()`, execute `SELECT pg_advisory_unlock(...)`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_advisory_lock.py -v`  
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add runtime_lock.py tests/test_advisory_lock.py
git commit -m "feat(lock): implement distributed PostgreSQL advisory lock in WorkerLock"
```

---

### Task 6: Implement Telethon StringSession Cloud Sync

**Files:**
- Modify: `login_userbot.py`
- Modify: `userbot/extrape_agent.py`
- Test: `tests/test_string_session_sync.py`

**Interfaces:**
- Consumes: `secret_store.py:encrypt_credential()`, `secret_store.py:decrypt_credential()`
- Produces: Encrypted `telethon_string_session` stored in `settings` table; automatic session restoration on new laptops.

- [ ] **Step 1: Write test for encrypted string session save and load**

```python
# tests/test_string_session_sync.py
from unittest.mock import MagicMock
from userbot.extrape_agent import load_string_session, save_string_session

def test_save_and_load_encrypted_string_session(monkeypatch):
    storage = {}
    monkeypatch.setattr("database.db_manager.get_setting", lambda k, d=None: storage.get(k, d))
    monkeypatch.setattr("database.db_manager.update_setting", lambda k, v: storage.update({k: v}))
    monkeypatch.setattr("secret_store.encrypt_credential", lambda v: f"enc_{v}")
    monkeypatch.setattr("secret_store.decrypt_credential", lambda v: v.replace("enc_", ""))

    save_string_session("session_token_xyz")
    assert storage["telethon_string_session"] == "enc_session_token_xyz"
    assert load_string_session() == "session_token_xyz"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_string_session_sync.py -v`  
Expected: FAIL (ImportError)

- [ ] **Step 3: Implement `save_string_session()` and `load_string_session()`**

In `login_userbot.py`: after successful interactive authentication, export `client.session.save()` string, encrypt via `encrypt_credential()`, and store in `settings` table.  
In `userbot/extrape_agent.py`: when connecting, check `load_string_session()`; if present, instantiate `TelegramClient(StringSession(token), API_ID, API_HASH)`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_string_session_sync.py -v`  
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add login_userbot.py userbot/extrape_agent.py tests/test_string_session_sync.py
git commit -m "feat(userbot): support encrypted Telethon StringSession for multi-device portability"
```

---

### Task 7: Build One-Click SQLite to Supabase Migration Utility

**Files:**
- Create: `scripts/migrate_to_supabase.py`
- Test: `tests/test_migrate_to_supabase.py`

**Interfaces:**
- Consumes: Local SQLite (`database/bot_data.db`), `database/pg_schema.sql`, `SUPABASE_DB_URL`.
- Produces: CLI tool `python scripts/migrate_to_supabase.py [--sqlite-path <path>] [--target-url <url>]`.

- [ ] **Step 1: Write test for migration script verification and dry-run**

```python
# tests/test_migrate_to_supabase.py
from scripts.migrate_to_supabase import get_migration_table_order

def test_migration_table_order_respects_foreign_keys():
    order = get_migration_table_order()
    # admin_users and channels before jobs and receipts
    assert order.index("channels") < order.index("job_channels")
    assert order.index("jobs") < order.index("job_channels")
    assert order.index("categories") < order.index("category_query_variants")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_migrate_to_supabase.py -v`  
Expected: FAIL (ModuleNotFoundError)

- [ ] **Step 3: Implement `scripts/migrate_to_supabase.py`**

Script connects to SQLite source and Supabase target:
1. Applies `database/pg_schema.sql` if tables do not exist.
2. Iterates tables in topological foreign-key order.
3. Batch inserts rows (`ON CONFLICT DO NOTHING`).
4. Compares and prints source vs target row counts.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_migrate_to_supabase.py -v`  
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add scripts/migrate_to_supabase.py tests/test_migrate_to_supabase.py
git commit -m "feat(scripts): add one-click SQLite to Supabase migration utility"
```

---

### Task 8: Full System Verification and Regression Testing

**Files:**
- Test: All tests in `tests/`

- [ ] **Step 1: Run full pytest suite across all 393+ tests**

Run: `.\.venv\Scripts\python.exe -m pytest -v`  
Expected: 100% PASS with 0 failures or regressions.

- [ ] **Step 2: Verify `main.py` startup and cache preloading**

Run: `.\.venv\Scripts\python.exe -c "from database import db_manager; db_manager.init_db(); from database.cache import get_fast_cache; print('Cache initialized:', get_fast_cache() is not None)"`  
Expected: "Cache initialized: True"

- [ ] **Step 3: Commit and summarize implementation**

```bash
git add .
git commit -m "chore: complete Supabase PostgreSQL and Fast Cache integration"
```

