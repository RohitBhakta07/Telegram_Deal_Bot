# Milestone 4 Review Report: DB Manager & Outbox Integration

## Review Summary
**Verdict**: REQUEST_CHANGES

The implementation establishes good test coverage against the local SQLite fallback and introduces valuable FastCache structures. However, rigorous adversarial analysis and code review revealed two **Critical** architectural bugs and two **Major** functional bugs that will cause immediate failures or severe connection leaks in PostgreSQL mode. No integrity violations were detected.

---

## 1. Observation

### Observation 1.1: Double Translation in `_PGCursorProxy.execute()` Turns Placeholders into Literal Text
- **Files**: `database/db_manager.py` (lines 81-90, 108-112), `database/outbox.py` (lines 21-23).
- In `database/db_manager.py`:
  ```python
  def _t(sql: str) -> str:
      if engine.is_postgres():
          return engine.translate_query(sql, "postgres")
      return sql

  class _PGCursorProxy:
      def execute(self, sql, params=None):
          ...
          translated = engine.translate_query(sql, "postgres")
          if params is None:
              return self._cursor.execute(translated)
          return self._cursor.execute(translated, params)
  ```
- When callers invoke `cur.execute(_t("SELECT value FROM settings WHERE key=?"), (key,))`:
  1. `_t(sql)` translates `?` to `%s` -> `"SELECT value FROM settings WHERE key=%s"`
  2. `_PGCursorProxy.execute()` translates the SQL a second time -> `"SELECT value FROM settings WHERE key=%%s"`
  3. When passed to psycopg with parameter `(key,)`, psycopg throws:
     ```text
     psycopg.ProgrammingError: the query has 0 placeholders but 1 parameters were passed
     ```

### Observation 1.2: Complete Connection Leak in `database/outbox.py`
- **File**: `database/outbox.py` (lines 86, 123, 204, 237, 301, 323, 445, 491, 515, 575, 627, 660, 684, 732, 753, 780, 820, 869).
- `Closes found: []` (0 instances of `.close()` across the entire file).
- In PostgreSQL mode, `db_manager._get_connection()` returns `_PGConnectionProxy(conn, pool)` which checks out a connection from `engine.get_pool().getconn()`.
- The connection is only returned to the pool if `conn.close()` is called.
- Because `conn.close()` is never called in `outbox.py`, and `engine.get_pool()` has `max_size=10`, 10 outbox queries exhaust the entire pool, causing all subsequent operations to block for 30 seconds and raise `psycopg_pool.PoolTimeout`.

### Observation 1.3: Caching Miss on Legacy / Global Deals in `is_link_already_sent()`
- **File**: `database/db_manager.py` (lines 810-817, 193-205, 866-870):
  ```python
  if engine.is_postgres():
      chans = cache.get_setting("_active_channels")
      if chans:
          channel_ids = [str(ch[0] if isinstance(ch, (list, tuple)) else ch) for ch in chans]
          return all(cache.is_delivered(pkey, ch_id) for ch_id in channel_ids)
      return cache.is_delivered(pkey, "")
  ```
- Legacy deals loaded from `sent_deals` in `preload_cache()` and deals recorded in `save_deal()` without `channel_id` record delivery with channel `""`.
- If active channels exist in `_active_channels`, `all(cache.is_delivered(pkey, ch_id) for ch_id in channel_ids)` is evaluated, which does not check `cache.is_delivered(pkey, "")`.
- As a result, deals previously sent or preloaded from `sent_deals` return `False` under PostgreSQL mode and are re-scraped/re-sent.

### Observation 1.4: Channel List Invalidation Missing in `add_channel()` and `delete_channel()`
- **File**: `database/db_manager.py` (lines 1009-1040):
  - `add_channel()` and `delete_channel()` do not invalidate or update `cache.get_setting("_active_channels")`.
  - In PostgreSQL mode, `is_link_already_sent()` checks against a stale list of channels.

### Observation 1.5: Duplicate Return Dead Code in `database/outbox.py`
- **File**: `database/outbox.py` (lines 878-902):
  - `get_unresolved_claims()` contains two identical list comprehension return statements consecutively.

---

## 2. Logic Chain

1. **Step 1 (Double Translation Bug)**:
   - Observation 1.1 shows `_t(sql)` translates queries before passing to `cursor.execute()`.
   - `_PGCursorProxy.execute()` unconditionally applies `engine.translate_query()` again.
   - `engine.translate_query()` escapes `%` characters into `%%`. Since `%s` contains a `%`, it becomes `%%s`.
   - In PostgreSQL / psycopg, `%%s` is an escaped `%` character with zero placeholders. Passing parameters triggers `psycopg.ProgrammingError`.
   - **Conclusion**: Parameterized queries in `db_manager.py` and `outbox.py` fail at runtime in PostgreSQL mode.

2. **Step 2 (Connection Pool Exhaustion Bug)**:
   - Observation 1.2 shows that `database/outbox.py` performs 18 separate database operations calling `db_manager._get_connection()`.
   - None of these 18 functions close `conn`.
   - In PostgreSQL mode, each checkout from `_pg_pool` (which has a hard limit of `max_size=10`) permanently holds the connection.
   - **Conclusion**: Outbox operations will hang and crash with `PoolTimeout` after only 10 operations.

3. **Step 3 (False Negative Scraping Deduplication)**:
   - Observation 1.3 shows that preloaded deals from `sent_deals` only register `""` in FastCache.
   - When active channels are configured, `is_link_already_sent()` only queries channel IDs and ignores `""`.
   - **Conclusion**: Scraper deduplication in PostgreSQL mode will report previously sent legacy deals as new, resulting in duplicate deal posts.

---

## 3. Caveats
- No integrity violations or cheating shortcuts were detected. The worker produced genuine implementation code and all existing 545 SQLite tests pass.
- The issues uncovered are specific to runtime behavior when running against PostgreSQL (`engine.is_postgres() == True`).

---

## 4. Conclusion & Required Changes

**Verdict**: REQUEST_CHANGES

### Required Changes:

1. **Fix Double Query Translation in `_PGCursorProxy` / `_t()`**:
   - In `_PGCursorProxy.execute(sql, params=None)` and `executemany()`:
     Do NOT re-translate the query if it has already been translated (or better, make `translate_query` idempotent so it does not turn `%s` into `%%s`, OR remove double translation by letting `_PGCursorProxy` handle query translation and making `_t(sql)` return `sql` unchanged when passed to proxies, or avoid calling `translate_query` in `_PGCursorProxy` if `_t` was already called).
2. **Close Connections or Use Context Managers in `database/outbox.py`**:
   - Every function in `database/outbox.py` that calls `conn = db_manager._get_connection()` MUST properly close `conn` in a `finally` block (or use `with db_manager._get_connection() as conn:`), returning connections to `_pg_pool`.
3. **Fix Scraping Deduplication in `is_link_already_sent()`**:
   - In `database/db_manager.py`, `is_link_already_sent()` should consider a product delivered if either `cache.is_delivered(pkey, "")` is True OR `all(cache.is_delivered(pkey, ch_id) for ch_id in channel_ids)` is True.
4. **Invalidate/Refresh Channels Cache in `add_channel` and `delete_channel`**:
   - Ensure `add_channel` and `delete_channel` update or invalidate `cache.set_setting("_active_channels", ...)`.
5. **Clean Up Dead Code in `get_unresolved_claims()`**:
   - Remove the duplicate return statement at lines 891-902 of `database/outbox.py`.

---

## 5. Verification Method

To verify the fixes independently:
1. **Double translation test**:
   ```python
   # With SUPABASE_DB_URL set, execute a parameterized query via db_manager
   from database import db_manager, engine
   # Verify query execution with parameters doesn't raise psycopg.ProgrammingError
   ```
2. **Outbox connection pool leak test**:
   ```python
   # Run 20 consecutive outbox calls with SUPABASE_DB_URL configured (mocked or real pool with max_size=10)
   # Assert no PoolTimeout occurs and all connections return to pool.
   ```
3. **Full regression test suite**:
   ```powershell
   .\.venv\Scripts\python.exe -m pytest tests/test_db_manager.py tests/test_outbox_recovery.py tests/test_e2e_architecture.py -v
   .\.venv\Scripts\python.exe -m pytest -q
   ```
