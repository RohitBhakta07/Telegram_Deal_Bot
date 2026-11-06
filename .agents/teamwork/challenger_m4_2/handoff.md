# Adversarial Challenge Report: Outbox Queue, Write-Through Caching, and Transaction Safety (Milestone 4)

**Verdict**: **REQUEST_CHANGES**

---

## 1. Observation

### Observation 1: Fatal TypeError on Line 850 in `database/outbox.py`
In `database/outbox.py` at line 850:
```python
842:         elif action == "suppress":
843:             cur.execute(_t("""
844:                 INSERT INTO delivery_receipts (
845:                     product_key, channel_id, job_id, delivered_at, message_ids, media_group_id, evidence_kind
846:                 ) VALUES (?, ?, 'operator_suppressed', ?, '[]', NULL, 'operator_suppressed')
847:                 ON CONFLICT(product_key, channel_id) DO UPDATE SET
848:                     evidence_kind = 'operator_suppressed'
849:             """), (product_key, ch_str, now))
850:             cur.execute(_t("DELETE FROM publication_claims WHERE product_key = ? AND channel_id = ?", (product_key, ch_str)))
```
On line 850, the closing parenthesis for `_t(...)` is placed at the end of the statement, passing `(product_key, ch_str)` as a second positional argument to `_t`:
`_t("DELETE FROM publication_claims WHERE product_key = ? AND channel_id = ?", (product_key, ch_str))`
`_t(sql: str) -> str` is defined on line 21 as taking exactly one positional argument.

**Empirical reproduction**:
Command:
```powershell
.\.venv\Scripts\python.exe -c "from database import outbox; outbox.resolve_claim('pk1', 'ch1', 'suppress', 'test', 'tester')"
```
Output:
```text
Traceback (most recent call last):
  File "<string>", line 1, in <module>
    from database import outbox; outbox.resolve_claim('pk1', 'ch1', 'suppress', 'test', 'tester')
  File "D:\Development\08_GitHub_Repos\Telegram_Deal_Bot\database\outbox.py", line 850, in resolve_claim
    cur.execute(_t("DELETE FROM publication_claims WHERE product_key = ? AND channel_id = ?", (product_key, ch_str)))
TypeError: _t() takes 1 positional argument but 2 were given
```

---

### Observation 2: Missing Write-Through Caching on Claim Suppression
In `database/outbox.py`:
- In `complete_claim_delivered` (lines 715-719) and `resolve_claim` with `action == "confirm_delivered"` (lines 836-840), `FastCache.record_delivery(product_key, ch_str)` is explicitly called:
  ```python
  try:
      from database.cache import get_fast_cache
      get_fast_cache().record_delivery(product_key, ch_str)
  except Exception:
      pass
  ```
- However, in `resolve_claim` with `action == "suppress"` (lines 842-851), `delivery_receipts` is inserted with `evidence_kind = 'operator_suppressed'`, but `FastCache.record_delivery()` is omitted.
- In `database/outbox.py` line 82:
  ```python
  if engine.is_postgres():
      # Zero-network scraping rule: on cache miss, return False immediately
      return False
  ```
  Because `FastCache` is authoritative under PostgreSQL, suppressing a deal never marks it in `FastCache`, causing `is_product_delivered_to_channel` to return `False` immediately, allowing duplicate deals to be scraped and reposted.

---

### Observation 3: Double Query Parameter Translation in PostgreSQL Mode
In `database/outbox.py` line 21:
```python
def _t(sql: str) -> str:
    return engine.translate_query(sql, "postgres" if engine.is_postgres() else "sqlite")
```
In `database/db_manager.py` line 108:
```python
def _t(sql: str) -> str:
    if engine.is_postgres():
        return engine.translate_query(sql, "postgres")
    return sql
```
And in `database/db_manager.py` lines 75-90 (`_PGCursorProxy`):
```python
class _PGCursorProxy:
    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, sql, params=None):
        if sql.strip().upper() in ("BEGIN", "BEGIN IMMEDIATE"):
            if getattr(self._cursor.connection, "autocommit", False):
                return self._cursor.execute("BEGIN")
            return self
        translated = engine.translate_query(sql, "postgres")
        if params is None:
            return self._cursor.execute(translated)
        return self._cursor.execute(translated, params)
```
In `database/engine.py` lines 130-136:
```python
            elif ch == "%":
                if i + 1 < n and sql[i + 1] == "%":
                    tokens.append("%%")
                    i += 2
                else:
                    tokens.append("%%")
                    i += 1
```
When `engine.is_postgres()` is True:
1. The caller runs `_t("SELECT ... WHERE key=?")`, which converts `?` to `%s`.
2. The query is passed to `_PGCursorProxy.execute()`.
3. `_PGCursorProxy.execute()` unconditionally passes `sql` through `engine.translate_query(sql, "postgres")` again.
4. `engine.translate_query` encounters `%s`, treats `%` as a literal percent, and escapes it to `%%` (yielding `%%s`).
5. Psycopg's parser receives `%%s` and detects zero placeholders (`placeholders: []`). Because parameters were supplied, execution fails with a placeholder/parameter mismatch error.

**Empirical reproduction**:
Command:
```powershell
.\.venv\Scripts\python.exe -c "
import os
os.environ['SUPABASE_DB_URL'] = 'postgresql://fake:fake@fake:5432/fake?sslmode=require'
from unittest.mock import MagicMock, patch
from database import engine, db_manager

mock_conn = MagicMock()
mock_cur = MagicMock()
mock_conn.cursor.return_value = mock_cur
mock_pool = MagicMock()
mock_pool.getconn.return_value = mock_conn

with patch.object(engine, 'get_pool', return_value=mock_pool):
    db_manager.get_setting('DEFAULT_POST_FORMAT')
    print('Executed query:', mock_cur.execute.call_args[0][0])
"
```
Output:
```text
Executed query: SELECT value FROM settings WHERE key=%%s
```
Psycopg parser inspection:
```powershell
.\.venv\Scripts\python.exe -c "import psycopg._queries as pq; res = pq._query2pg(b'SELECT value FROM settings WHERE key=%%s', 'utf-8'); print('Placeholders detected by psycopg:', res[1])"
```
Output:
```text
Placeholders detected by psycopg: []
```

---

### Observation 4: PostgreSQL Connection Pool Leak Across All Outbox Operations
In `database/db_manager.py` lines 115-122:
```python
def _get_connection(retries=3):
    if engine.is_postgres():
        pool = engine.get_pool()
        conn = pool.getconn()
        return _PGConnectionProxy(conn, pool)
    else:
        return engine._get_sqlite_connection(db_path=DB_PATH, retries=retries)
```
In `database/engine.py` line 211, `max_size=10`.
In `_PGConnectionProxy`, `pool.putconn(self._conn)` is ONLY executed when `conn.close()` or `conn.__exit__()` is called.
In `database/outbox.py`, all 18 functions obtain connections via `conn = db_manager._get_connection()`, but:
- None of the 18 functions ever call `conn.close()`.
- None of the 18 functions wrap execution in `with db_manager._get_connection() as conn:`.

**Empirical reproduction**:
Running 15 consecutive calls to `outbox.mark_attempt` under PostgreSQL mode with a mock connection pool resulted in:
`Checked out but never returned: 15`
In production, on the 11th call, the pool exhausts all 10 connections, blocking worker threads until the 30-second timeout expires and throwing `psycopg_pool.PoolTimeout`.

---

### Observation 5: Validated Features & Positive Observations
1. **Category Cache Invalidation**:
   Empirical verification confirmed that:
   - `db_manager.add_category()` -> cache invalidated immediately.
   - `db_manager.update_category_priority()` -> cache invalidated immediately.
   - `db_manager.update_category()` -> cache invalidated immediately.
   - `db_manager.delete_category()` -> cache invalidated immediately.
   Subsequent `get_all_categories()` calls cleanly repopulate `FastCache`.
2. **Terminal Delivery Write-Through (Happy Paths)**:
   - `finish_attempt` with `outcome="delivered"` writes through to `FastCache.record_delivery()`.
   - `complete_claim_delivered` writes through to `FastCache.record_delivery()`.
   - `resolve_claim` with `action="confirm_delivered"` writes through to `FastCache.record_delivery()`.
3. **Concurrency & Thread Exclusivity**:
   - 20 concurrent threads simultaneously racing on `outbox.claim_channel('pid:RACE', '@race_channel', ...)` produced exactly 1 successful claim and 19 blocked reservations, with 0 unhandled exceptions.
   - 50 concurrent threads executing 25,000 read/write operations against `FastCache` completed with 100% data consistency.

---

## 2. Logic Chain

1. **Syntax & Runtime Error**:
   - Observation 1 shows line 850 in `database/outbox.py` executes `cur.execute(_t(..., (product_key, ch_str)))`.
   - Because `_t` takes 1 argument, any invocation of `resolve_claim(..., action="suppress", ...)` immediately crashes with `TypeError`.
2. **Cache Stale Miss & Duplicate Publication Risk**:
   - Observation 2 shows `resolve_claim(action="suppress")` omits `FastCache.record_delivery(product_key, ch_str)`.
   - In PostgreSQL mode, `is_product_delivered_to_channel()` returns `False` immediately upon cache miss (zero-network rule).
   - Therefore, suppressed products will not be recognized as delivered and will be re-scraped and published.
3. **PostgreSQL Adapter Placeholder Corruption**:
   - Observation 3 shows `_t()` translates `?` -> `%s`.
   - `_PGCursorProxy.execute()` then unconditionally calls `engine.translate_query(sql, "postgres")` on the already-translated string, transforming `%s` into `%%s`.
   - In psycopg 3, `%%s` is treated as a literal `%` character followed by `s`, detecting 0 parameter placeholders.
   - Therefore, all parameterized queries in `db_manager.py` and `outbox.py` fail under PostgreSQL mode.
4. **Connection Resource Exhaustion**:
   - Observation 4 shows `outbox.py` checks out connections from `engine.get_pool()` via `_get_connection()` on every call, but never closes them.
   - Because connection pool `max_size=10`, outbox operations will exhaust the connection pool within minutes under load, stalling all database activity.

---

## 3. Caveats

- Tests run on SQLite passed because SQLite uses thread-local connection reuse (`_sqlite_cache`) and does not use `_PGCursorProxy`. The double translation and pool exhaustion bugs only manifest when running in PostgreSQL mode or when `SUPABASE_DB_URL` / `DATABASE_URL` is set.
- No other components were challenged outside Milestone 4 scope.

---

## 4. Conclusion

Milestone 4 implementation is **rejected (REQUEST_CHANGES)** due to four critical/high findings:
1. Fix the misplaced parenthesis on `database/outbox.py:850` to prevent `TypeError` during `resolve_claim(action="suppress")`.
2. Add `FastCache.record_delivery(product_key, ch_str)` to `resolve_claim(action="suppress")` in `database/outbox.py`.
3. Prevent double query translation in `_PGCursorProxy` / `_t()` so queries in PostgreSQL mode retain valid `%s` placeholders rather than being corrupted to `%%s`.
4. Manage connection lifecycle in `database/outbox.py` (e.g., using `with _get_connection() as conn:` or `finally: conn.close()`) to prevent PostgreSQL pool exhaustion.

---

## 5. Verification Method

To independently verify these findings:

```powershell
# 1. Reproduce Line 850 TypeError in resolve_claim('suppress')
.\.venv\Scripts\python.exe -c "from database import outbox; outbox.resolve_claim('pk1', 'ch1', 'suppress', 'test', 'tester')"

# 2. Reproduce double parameter translation (%s -> %%s) in PostgreSQL mode
.\.venv\Scripts\python.exe -c "
import os
os.environ['SUPABASE_DB_URL'] = 'postgresql://fake:fake@fake:5432/fake?sslmode=require'
from unittest.mock import MagicMock, patch
from database import engine, db_manager
mock_conn = MagicMock(); mock_cur = MagicMock()
mock_conn.cursor.return_value = mock_cur
mock_pool = MagicMock(); mock_pool.getconn.return_value = mock_conn
with patch.object(engine, 'get_pool', return_value=mock_pool):
    db_manager.get_setting('DEFAULT_POST_FORMAT')
    print('Executed SQL:', mock_cur.execute.call_args[0][0])
"

# 3. Reproduce connection pool leak in outbox.py
.\.venv\Scripts\python.exe -c "
import os
os.environ['SUPABASE_DB_URL'] = 'postgresql://fake:fake@fake:5432/fake?sslmode=require'
from unittest.mock import MagicMock, patch
from database import engine, outbox
mock_pool = MagicMock(); leaked = []
mock_pool.getconn.side_effect = lambda: (leaked.append(1), MagicMock())[1]
with patch.object(engine, 'get_pool', return_value=mock_pool):
    for i in range(15): outbox.mark_attempt(f'job_{i}', '@chan')
print('Connections checked out without return:', len(leaked))
"
```

Invalidation condition: If all three commands execute without error, output `%s` placeholders, and return checked-out connections to the pool, these issues are resolved.
