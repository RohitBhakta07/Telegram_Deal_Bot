# Handoff Report: Database, Outbox, and Caching Architecture Survey

## 1. Observation

Direct code observations from inspecting the codebase:

### 1.1 Connection & Transaction Handling (`database/db_manager.py`)
- **Connection Caching Pattern** (`database/db_manager.py:17-38`):
  ```python
  _connection_cache = threading.local()

  def _get_connection(retries=3):
      """SQLite connection with retry logic and per-thread caching."""
      if hasattr(_connection_cache, 'conn') and getattr(_connection_cache, 'db_path', None) == DB_PATH:
          try:
              _connection_cache.conn.execute("SELECT 1")
              return _connection_cache.conn
          except (sqlite3.ProgrammingError, sqlite3.OperationalError):
              pass
      for attempt in range(retries):
          try:
              conn = sqlite3.connect(DB_PATH, timeout=15)
              _enable_secure_db_pragmas(conn)
              _connection_cache.conn = conn
              _connection_cache.db_path = DB_PATH
              return conn
          except sqlite3.OperationalError as e:
              if attempt < retries - 1:
                  time.sleep(0.5)
              else:
                  raise e
  ```
- **PRAGMAs** (`database/db_manager.py:40-46`):
  ```python
  def _enable_secure_db_pragmas(conn):
      conn.execute("PRAGMA journal_mode=WAL")
      conn.execute("PRAGMA synchronous=NORMAL")
      conn.execute("PRAGMA temp_store=MEMORY")
      conn.execute("PRAGMA foreign_keys=ON")
      conn.execute("PRAGMA secure_delete=ON")
  ```
  PostgreSQL does not support SQLite `PRAGMA` statements; executing them on psycopg raises a `psycopg.errors.SyntaxError`.
- **Per-Call `conn.close()` in `finally:` Blocks**:
  In `db_manager.py`, almost every function calls `conn.close()` inside `finally:`:
  Lines 282, 297, 308, 319, 354, 370, 392, 401, 429, 440, 450, 460, 469, 480, 491, 510, 521, 531, 549, 577, 590, 615, 625, 649, 659, 675, 687, 704, 716, 725.
  Closing the connection every call destroys thread-local caching in SQLite (causing re-connect on next call). In Supabase PostgreSQL, creating new TCP/TLS connections per query would incur 100-300ms latency per call, requiring a true connection pool (`psycopg_pool.ConnectionPool`).
- **Connection Usage in `database/outbox.py`**:
  Unlike `db_manager.py`, `outbox.py` NEVER calls `conn.close()` (lines 70, 100, 179, 212, 276, 297, 413, 459, 483, 542, 591, 624, 648, 689, 710, 737, 777, 821). It reuses the connection returned by `db_manager._get_connection()`.
- **Transaction Directives**:
  `conn.execute("BEGIN IMMEDIATE")` is called in:
  - `database/outbox.py:598` in `claim_channel()`
  - `database/category_repository.py:63, 291, 370, 496, 711, 745, 792`
  - `analyzer/search_scheduler.py:105, 226, 265`
  - `dashboard/category_editor.py:31`
  - `database/migrations.py:460, 471, 482, 493`
  PostgreSQL has no `BEGIN IMMEDIATE` syntax. In psycopg 3, executing `BEGIN IMMEDIATE` raises `psycopg.errors.SyntaxError`.

### 1.2 Query Dialects & Parameter Placeholders
- **Parameter Placeholders**:
  149 occurrences of `?` placeholders were measured in `database/db_manager.py`, `database/outbox.py`, and `database/category_repository.py`. PostgreSQL psycopg uses `%s`.
- **Literal `%` signs in SQL**:
  `database/outbox.py:83`:
  ```python
  cur.execute(
      "SELECT product_key FROM delivery_receipts WHERE channel_id = ? AND (product_key LIKE 'http://%' OR product_key LIKE 'https://%')",
      (ch_str,)
  )
  ```
  In psycopg 3, `%` characters in queries passed with parameters must be escaped as `%%`, or psycopg's client-side formatting will fail with `TypeError: not enough arguments for format string`.
- **`INSERT OR IGNORE` Statements**:
  - `database/db_manager.py:207`: `INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)`
  - `database/db_manager.py:621`: `INSERT OR IGNORE INTO channel_deliveries (original_link, channel_id) VALUES (?, ?)`
  - `database/outbox.py:667`: `INSERT OR IGNORE INTO channel_deliveries (original_link, channel_id) VALUES (?, ?)`
  - `database/category_repository.py:350`: `INSERT OR IGNORE INTO tree_metadata ...`
  In PostgreSQL, `INSERT OR IGNORE` is invalid syntax and must be `INSERT INTO ... ON CONFLICT DO NOTHING`.
- **`REPLACE INTO` Statements**:
  - `database/db_manager.py:655`: `REPLACE INTO settings (key, value) VALUES (?, ?)`
  - `database/db_manager.py:670`: `REPLACE INTO runtime_state (key, value, updated_at) VALUES (?, ?, ?)`
  - `database/category_repository.py:121`: `INSERT OR REPLACE INTO tree_metadata (key, value, updated_at) VALUES ('revision', '1', ?)`
  In PostgreSQL, `REPLACE INTO` does not exist; it must be written as `INSERT INTO ... ON CONFLICT (...) DO UPDATE SET ... = EXCLUDED....`.
- **Date/Timestamp Functions**:
  - `database/db_manager.py:517`:
    ```python
    cursor.execute("SELECT COUNT(*) FROM sent_deals WHERE DATE(timestamp) = DATE('now')")
    ```
    In PostgreSQL, `DATE('now')` causes `invalid input syntax for type timestamp: "now"`. PostgreSQL requires `CURRENT_DATE`.
- **Exception Classes**:
  `database/db_manager.py:591` and `705`:
  ```python
  except sqlite3.IntegrityError:
  ```
  In PostgreSQL, psycopg raises `psycopg.IntegrityError`. Catching only `sqlite3.IntegrityError` fails to catch PostgreSQL unique constraint collisions.

### 1.3 Deduplication & Receipt Functions
- **`is_link_already_sent(original_link)`** (`database/db_manager.py:551-578`):
  Extracts `pkey = extract_product_key(original_link)`. Queries `delivery_receipts` by `pkey`, queries `channel_deliveries` by `original_link`, queries `channels` to check `channels.issubset(delivered)`, and falls back to `sent_deals WHERE original_link=?`.
- **`is_product_delivered_to_channel(product_key, channel_id)`** (`database/outbox.py:67-96`):
  Queries `delivery_receipts WHERE product_key = ? AND channel_id = ?`, then legacy `LIKE 'http%'`.
- **`is_product_delivered_or_active(product_key, channel_id)`** (`database/outbox.py:97-138`):
  Checks permanent `delivery_receipts`, active `jobs`/`job_channels`, and active `publication_claims`.
- **`save_deal()`** (`database/db_manager.py:579-593`):
  Inserts into `sent_deals (title, original_link, affiliate_link, category, product_image, post_type)`.
- **Receipts Recording**:
  - `outbox.finish_attempt(...)` (`outbox.py:316-324`): Inserts into `delivery_receipts` with `evidence_kind='telegram_verified'` using `ON CONFLICT(product_key, channel_id) DO UPDATE SET ...`.
  - `outbox.complete_claim_delivered(...)` (`outbox.py:656-670`): Inserts into `delivery_receipts` AND `channel_deliveries`, then deletes from `publication_claims`.
  - `db_manager.record_channel_delivery(...)` (`db_manager.py:618-626`): Inserts into `channel_deliveries`.

### 1.4 Dependencies & Schema
- `requirements.txt`: Currently lacks `psycopg`. Requires `psycopg[binary]>=3.1.18`.
- 22 tables across `database/migrations.py` (v1 to v4):
  `admin_users`, `settings`, `channels`, `categories`, `flash_keywords`, `sent_deals`, `channel_deliveries`, `jobs`, `job_channels`, `delivery_receipts`, `credential_checks`, `runtime_state`, `audit_events`, `category_query_variants`, `category_sibling_state`, `category_attempt_state`, `search_tasks`, `tree_metadata`, `publication_claims`, `search_target_state`, `search_task_context`, `schema_version`.
- Test suite: Exactly 393 pytest tests currently collected and passing 100% on SQLite.

---

## 2. Logic Chain

1. **Dual-Engine Abstraction**:
   - Because `db_manager.py`, `outbox.py`, and `category_repository.py` call `_get_connection()`, routing `_get_connection()` through `database/engine.py:get_db_connection()` provides central control over backend selection (PostgreSQL vs SQLite) without rewriting business logic in every module.
   - Because PostgreSQL uses `%s` placeholders and SQLite uses `?`, a unified `translate_query(sql, backend)` function must translate `?` to `%s` when `backend == "postgres"`.
   - Because `outbox.py:83` uses `LIKE 'http://%'`, query translation must distinguish between parameter placeholders (`?` -> `%s`) and literal percent signs (`%` -> `%%`) so psycopg does not fail during query formatting.
   - Because `BEGIN IMMEDIATE` is pervasive in outbox and scheduler code, `translate_query` must translate `BEGIN IMMEDIATE` to `BEGIN` (or manage psycopg transaction state).
   - Because `DATE('now')` is used in `db_manager.py:517`, translation must convert `DATE('now')` to `CURRENT_DATE`.
   - Because `INSERT OR IGNORE` and `REPLACE INTO` are non-standard SQLite dialects, translating or rewriting them as standard `INSERT ... ON CONFLICT (...) DO ...` ensures compatibility on both engines.

2. **Fast Cache Architecture**:
   - Scraper throughput depends on instant duplicate checks. If `is_link_already_sent` or `is_product_delivered_to_channel` makes synchronous network roundtrips to Supabase (50-150ms per check, with dozens of checks per round), scraping will be throttled.
   - To eliminate network roundtrips, `database/cache.py` must maintain an in-memory `FastCache` preloaded at startup:
     - `receipts`: `Dict[str, Set[str]]` mapping `product_key -> set of channel_ids` (from 30-day `delivery_receipts` + `channel_deliveries`).
     - `sent_links`: `Set[str]` containing recent `original_link`s from `sent_deals`.
     - `channels`: `Set[str]` of configured channel IDs.
     - `categories`: Cached category list for scheduler.
     - `settings`: Cached dictionary of settings.
   - When checking duplicates:
     - `FastCache.is_delivered(product_key, channel_id)` checks `channel_id in receipts.get(product_key, set())` in ~0.001ms.
     - `FastCache.is_link_sent(original_link)` checks `channels.issubset(receipts.get(pkey, set()))` or `original_link in sent_links` in ~0.001ms.
     - Review Focus #2 explicitly mandates: A cache miss must immediately return False without querying remote Supabase.
   - When mutating state:
     - `complete_claim_delivered`, `finish_attempt`, and `save_deal` must write to DB and update the in-memory cache (write-through).
     - Category and setting edits must write to DB and invalidate/update the cache.

3. **Connection Pooling & Failure Recovery**:
   - Unlike SQLite (file lock, local disk), Supabase PostgreSQL connects over WAN TCP/TLS. Transient drops, packet loss, and idle timeouts can break connections.
   - Using `psycopg_pool.ConnectionPool(min_size=1, max_size=10, timeout=30)` with `check=ConnectionPool.check_connection` ensures broken connections are automatically detected, discarded, and reconnected before running queries.
   - Advisory locking (`pg_try_advisory_lock(0x4445414C)` in `runtime_lock.py`) requires a persistent session connection: closing or returning the connection to the pool releases the lock. Therefore, the advisory lock must hold a dedicated connection for the process lifetime.

---

## 3. Caveats

1. **Test Suite Isolation**:
   In existing pytest suites (`test_db_manager.py`, `test_audit_regressions.py`), tests use dynamic temporary databases (`tmp_path / 'pipeline.db'`). If `FastCache` is a global singleton that retains state across tests, cross-test pollution can occur. `FastCache` must be reset/cleared whenever `db_manager.init_db()` is called or during pytest fixtures.
2. **PostgreSQL Identity vs SQLite Auto-Increment**:
   When migrating SQLite data to Supabase (`scripts/migrate_to_supabase.py`), tables must use `BIGINT GENERATED BY DEFAULT AS IDENTITY` (not `ALWAYS`), so explicit `id` values can be inserted. After migration, `SELECT setval(pg_get_serial_sequence(table, 'id'), coalesce(max(id), 1))` must be executed to keep sequences synchronized.
3. **Transaction State in psycopg 3**:
   In psycopg 3, connections default to `autocommit=False`. Executing `BEGIN` when a transaction is already initiated raises `ActiveSqlTransaction`. `database/engine.py` must manage transaction blocks cleanly (`with conn.transaction():` or ensuring autocommit alignment).

---

## 4. Conclusion

1. **Dual-Engine Feasibility**:
   A lightweight adapter in `database/engine.py` connecting via `psycopg` (when `SUPABASE_DB_URL` / `DATABASE_URL` is set with `sslmode=require`) or `sqlite3` (fallback) will cleanly support all 22 tables and existing queries.
2. **Required Query Translations in Adapter**:
   - `?` -> `%s`
   - Preserve `%%` literals and escape unescaped `%` (e.g. `LIKE 'http://%'`)
   - `BEGIN IMMEDIATE` -> `BEGIN` (or manage via transaction context)
   - `INSERT OR IGNORE INTO` -> `INSERT INTO ... ON CONFLICT DO NOTHING`
   - `REPLACE INTO` -> `INSERT INTO ... ON CONFLICT (key) DO UPDATE SET ...`
   - `DATE('now')` -> `CURRENT_DATE`
   - Ignore `PRAGMA` statements when running on PostgreSQL.
3. **Cache Architecture**:
   `database/cache.py` should implement a thread-safe `FastCache` preloading 30-day delivery receipts, sent deals, channels, categories, and settings. Scraper deduplication functions (`is_link_already_sent` and `is_product_delivered_to_channel`) will resolve exclusively against this cache, fulfilling the sub-millisecond requirement.
4. **Outbox Compatibility**:
   `database/outbox.py` already routes all DB access through `db_manager._get_connection()` and uses standard `ON CONFLICT(product_key, channel_id) DO UPDATE SET`, which PostgreSQL natively supports. Translating `BEGIN IMMEDIATE` in `claim_channel` and handling `_ensure_claims_table` ensures seamless dual-engine execution.

---

## 5. Verification Method

To independently verify all findings and validate the conclusions:

1. **Check 393 Existing Pytest Tests**:
   ```bash
   .\.venv\Scripts\python.exe -m pytest -q
   ```
   Expected: `393 passed`.

2. **Verify Query Translation Targets**:
   Inspect specific SQL patterns in code:
   - `database/outbox.py:83` for `LIKE 'http://%'`
   - `database/outbox.py:598` for `BEGIN IMMEDIATE`
   - `database/db_manager.py:207, 621` for `INSERT OR IGNORE`
   - `database/db_manager.py:655, 670` for `REPLACE INTO`
   - `database/db_manager.py:517` for `DATE('now')`

3. **Verify Table Count**:
   Inspect `database/migrations.py` to confirm the 22 tables match the list in Task 1 of the implementation plan.
