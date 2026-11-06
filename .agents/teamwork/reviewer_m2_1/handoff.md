# Review & Adversarial Critique: Milestone 2 — Database Adapter & Query Translation Layer

## Review Summary

**Verdict**: REQUEST_CHANGES

Milestone 2 implementation in `database/engine.py` and `tests/test_database_engine.py` has high quality, clean code structure, genuine SQL translation parsing, and 100% test pass rates across the test suite (458 tests). There are NO integrity violations or dummy facades.

However, an adversarial stress-test revealed a **Critical defect** in how retry logic was wrapped around `@contextmanager` generators in `get_db_cursor()` and `get_db_connection()`. When any query error or transient database exception (e.g. `sqlite3.OperationalError` such as "no such table" or lock contention) occurs inside the caller's `with` block, Python's generator mechanism attempts to retry and `yield` a second time after `gen.throw()`, crashing with:
```
RuntimeError: generator didn't stop after throw()
```
This masks the actual database exception and breaks error handling for callers. In addition, two minor improvements around whitespace URL handling and `connect_postgres()` test coverage were identified.

---

## 1. Observation

### 1.1 Direct Code Observations
1. **Generator Retry Loop Wrapping `yield`**:
   In `database/engine.py:280-314` (`get_db_cursor()`):
   ```python
   @contextmanager
   def get_db_cursor(...) -> Generator[Any, None, None]:
       last_exc = None
       transient_exceptions = _get_transient_exceptions()
       for attempt in range(retries):
           try:
               with get_db_connection(dsn=dsn, db_path=db_path, retries=1) as conn:
                   cur = conn.cursor()
                   try:
                       yield cur
                       conn.commit()
                       return
                   except Exception:
                       conn.rollback()
                       raise
                   finally:
                       cur.close()
           except transient_exceptions as exc:
               last_exc = exc
               if attempt < retries - 1:
                   time.sleep(retry_delay)
               else:
                   raise last_exc
   ```
   And in `database/engine.py:259-274` (`get_db_connection()`):
   ```python
       if is_postgres():
           pool = get_pool(dsn)
           last_exc = None
           transient_exceptions = _get_transient_exceptions()
           for attempt in range(retries):
               try:
                   with pool.connection() as conn:
                       yield conn
                   return
               except transient_exceptions as exc:
                   last_exc = exc
                   if attempt < retries - 1:
                       time.sleep(retry_delay)
                   else:
                       raise last_exc
   ```

2. **Reproduction Command & Direct Output**:
   Running a query on a nonexistent table using `get_db_cursor`:
   ```powershell
   .\.venv\Scripts\python.exe -c "
   from database.engine import get_db_cursor
   try:
       with get_db_cursor(db_path=':memory:') as cur:
           cur.execute('SELECT * FROM does_not_exist')
   except Exception as e:
       print('Caught exception:', type(e), e)
   "
   ```
   **Verbatim Result**:
   ```
   Caught exception: <class 'RuntimeError'> generator didn't stop after throw()
   ```
   Expected: `<class 'sqlite3.OperationalError'> no such table: does_not_exist`.

3. **Whitespace URL Evaluation in `is_postgres()` / `get_postgres_url()`**:
   In `database/engine.py:39`:
   ```python
   url = os.environ.get("SUPABASE_DB_URL") or os.environ.get("DATABASE_URL")
   ```
   If `SUPABASE_DB_URL="   "` (whitespace) and `DATABASE_URL="postgresql://valid"`, `os.environ.get("SUPABASE_DB_URL")` is truthy, preventing the fallback from evaluating `DATABASE_URL`. The subsequent `url.strip()` is empty, causing `is_postgres()` to return `False`.

4. **Missing Unit Test for `connect_postgres()`**:
   `connect_postgres()` is implemented in `database/engine.py:230-237` but has no unit test in `tests/test_database_engine.py`.

### 1.2 Test Suite Execution Results
- Unit tests (`tests/test_database_engine.py`):
  `.\.venv\Scripts\python.exe -m pytest tests/test_database_engine.py -v` -> 20 passed in 0.34s.
- E2E Architecture tests (`tests/test_e2e_architecture.py`):
  `.\.venv\Scripts\python.exe -m pytest tests/test_e2e_architecture.py -v` -> 33 passed in 0.69s.
- Full regression suite:
  `.\.venv\Scripts\python.exe -m pytest -q` -> 458 passed in 53.73s.

---

## 2. Logic Chain

1. **Context Manager Protocol**:
   - In Python, `@contextmanager` turns a generator into a context manager.
   - When entering a `with` block, `next()` advances the generator to its first `yield`.
   - If an exception occurs within the caller's `with` block, the context manager's `__exit__` method invokes `gen.throw(exc)`.
   - If the generator catches this exception and advances to another `yield` statement rather than exiting or re-raising, Python's `contextlib` immediately raises `RuntimeError("generator didn't stop after throw()")`.
2. **Defect in `get_db_cursor` & `get_db_connection`**:
   - `sqlite3.OperationalError` (which includes table not found, lock contention, disk errors) and `psycopg.OperationalError` are in `transient_exceptions`.
   - The retry loops in `get_db_cursor` and `get_db_connection` wrap around the `yield` statement.
   - Therefore, any database exception during query execution inside the caller's `with` block causes the retry loop to attempt another iteration and hit `yield` a second time, triggering `RuntimeError`.
   - The caller never receives the actual `OperationalError`, corrupting exception handling and transaction rollback semantics.
3. **Correct Architectural Separation**:
   - Retries should ONLY apply to connection *acquisition* (connecting to SQLite or borrowing from `psycopg_pool.ConnectionPool`).
   - Once a connection/cursor is yielded to the caller, no retry loop should surround the caller's code block. If the caller raises an exception, the generator must only rollback, close the cursor/connection, and allow the exception to propagate.

---

## 3. Caveats

- The current 458-test suite passed because existing tests either execute error-free queries or test exceptions prior to cursor yield (e.g. `mock_pool.connection` failing on acquisition). No previous test asserted that a query execution error inside `get_db_cursor` propagates `sqlite3.OperationalError`.
- Live PostgreSQL tests were not run against a remote Supabase cluster; all tests were run locally via mocks and SQLite fallback as specified in the original request.

---

## 4. Findings & Actionable Fix Guidance

### [Critical] Finding 1: Context Manager Retry Loop Causes `generator didn't stop after throw()`
- **Where**: `database/engine.py:259-274` (`get_db_connection`) and `database/engine.py:280-314` (`get_db_cursor`).
- **Why**: Wrapping `yield` inside a retry loop for `transient_exceptions` violates Python's generator context manager protocol. When a query fails with `sqlite3.OperationalError` or `psycopg.OperationalError`, the generator catches it, loops, and attempts to `yield` again, raising `RuntimeError: generator didn't stop after throw()`.
- **Suggested Fix**:
  1. In `get_db_connection()`: Wrap only connection acquisition in the retry loop. Once acquired, yield `conn` outside the retry loop:
     ```python
     @contextmanager
     def get_db_connection(
         dsn: Optional[str] = None,
         db_path: Optional[str] = None,
         retries: int = 3,
         retry_delay: float = 0.5,
     ) -> Generator[Any, None, None]:
         if is_postgres():
             pool = get_pool(dsn)
             transient_exceptions = _get_transient_exceptions()
             last_exc = None
             conn_ctx = None
             for attempt in range(retries):
                 try:
                     conn_ctx = pool.connection()
                     conn = conn_ctx.__enter__()
                     break
                 except transient_exceptions as exc:
                     last_exc = exc
                     if attempt < retries - 1:
                         time.sleep(retry_delay)
                     else:
                         raise last_exc
             try:
                 yield conn
             finally:
                 if conn_ctx is not None:
                     import sys
                     conn_ctx.__exit__(*sys.exc_info())
         else:
             conn = _get_sqlite_connection(db_path=db_path, retries=retries, retry_delay=retry_delay)
             yield conn
     ```
  2. In `get_db_cursor()`: Delegate connection acquisition and retries entirely to `get_db_connection()`. Remove the outer retry loop around `with get_db_connection(...)`:
     ```python
     @contextmanager
     def get_db_cursor(
         dsn: Optional[str] = None,
         db_path: Optional[str] = None,
         retries: int = 3,
         retry_delay: float = 0.5,
     ) -> Generator[Any, None, None]:
         """Context manager yielding a database cursor with automatic commit and rollback."""
         with get_db_connection(
             dsn=dsn,
             db_path=db_path,
             retries=retries,
             retry_delay=retry_delay,
         ) as conn:
             cur = conn.cursor()
             try:
                 yield cur
                 conn.commit()
             except Exception:
                 try:
                     conn.rollback()
                 except Exception:
                     pass
                 raise
             finally:
                 cur.close()
     ```
  3. In `tests/test_database_engine.py`: Add a test verifying that `sqlite3.OperationalError` (e.g. `SELECT * FROM does_not_exist`) propagates properly from inside `get_db_cursor()`.

### [Minor] Finding 2: Whitespace Handling in `is_postgres()` / `get_postgres_url()`
- **Where**: `database/engine.py:39`, `45`.
- **Why**: `url = os.environ.get("SUPABASE_DB_URL") or os.environ.get("DATABASE_URL")` treats whitespace-only `SUPABASE_DB_URL="   "` as truthy, preventing fallback to `DATABASE_URL`.
- **Suggested Fix**:
  ```python
  url = (os.environ.get("SUPABASE_DB_URL") or "").strip() or (os.environ.get("DATABASE_URL") or "").strip()
  ```

### [Minor] Finding 3: `connect_postgres()` Flexibility & Missing Test Coverage
- **Where**: `database/engine.py:230-237` and `tests/test_database_engine.py`.
- **Why**: `connect_postgres(dsn: Optional[str] = None)` does not accept `**kwargs` (e.g. `autocommit=True` which is needed for advisory locks in M5), and lacks a direct unit test in `tests/test_database_engine.py`.
- **Suggested Fix**: Add `**kwargs` support to `connect_postgres` (`return psycopg.connect(enforce_ssl(target_dsn), **kwargs)`) and add a unit test in `tests/test_database_engine.py`.

### [Minor] Finding 4: Clear Thread-Local SQLite Cache in `reset_pool()`
- **Where**: `database/engine.py:218-228`.
- **Why**: `reset_pool()` closes PostgreSQL pool but leaves open SQLite connections in `_sqlite_cache`, which can retain file locks across tests on Windows.
- **Suggested Fix**: Close `_sqlite_cache.conn` if present and delete attributes `conn` and `db_path`.

---

## 5. Adversarial Challenge Report

### Overall Risk Assessment: HIGH (due to Finding 1 breaking query error handling)

### Challenges
1. **Challenge 1: Query Operational Failure inside Context Manager**
   - **Assumption challenged**: Wrapping `yield cur` in a `transient_exceptions` retry loop cleanly handles retries.
   - **Attack scenario**: Caller executes a query that triggers an operational error (e.g. table lock timeout, unknown table, query cancellation).
   - **Blast radius**: Complete crash with `RuntimeError: generator didn't stop after throw()`. All caller exception handling for database errors fails.
   - **Mitigation**: Move retry loop to connection acquisition; let query exceptions propagate after rollback.

2. **Challenge 2: Environment Variable Precedence with Whitespace**
   - **Assumption challenged**: `os.environ.get("SUPABASE_DB_URL") or os.environ.get("DATABASE_URL")` handles blank values.
   - **Attack scenario**: Deployment `.env` defines `SUPABASE_DB_URL=" "` and `DATABASE_URL="postgresql://..."`.
   - **Blast radius**: System defaults to SQLite instead of connecting to PostgreSQL.
   - **Mitigation**: Strip each environment variable before evaluating truthiness.

---

## 6. Verified Claims

- `is_postgres()` correctly detects unset and non-empty URLs (verified via `TestBackendSelection`).
- `enforce_ssl()` correctly enforces `sslmode=require` (verified via `TestSSLEnforcement`).
- `translate_query()` converts `?` to `%s`, preserves `?` inside literals, escapes `%` to `%%`, preserves `%%`, and normalizes `DATE('now')` and `BEGIN IMMEDIATE` (verified via `TestQueryTranslation`).
- PostgreSQL connection pool initializes with SSL and connection check (verified via `test_postgres_pool_creation_enforces_ssl`).
- Full test suite has zero regressions on SQLite (458 passed).

---

## 7. Conclusion

Milestone 2 implementation is nearly complete and genuinely well-crafted, but cannot be approved until Finding 1 (`generator didn't stop after throw()`) is resolved. The fixes are straightforward and scoped strictly to `database/engine.py` and `tests/test_database_engine.py`.

---

## 8. Verification Method

To verify after applying the fixes:
```powershell
# 1. Verify OperationalError propagates cleanly:
.\.venv\Scripts\python.exe -c "
from database.engine import get_db_cursor
import sqlite3
try:
    with get_db_cursor(db_path=':memory:') as cur:
        cur.execute('SELECT * FROM does_not_exist')
except sqlite3.OperationalError:
    print('PASS: sqlite3.OperationalError propagated cleanly')
except Exception as e:
    print('FAIL:', type(e), e)
"

# 2. Run engine unit tests:
.\.venv\Scripts\python.exe -m pytest tests/test_database_engine.py -v

# 3. Run architectural e2e tests:
.\.venv\Scripts\python.exe -m pytest tests/test_e2e_architecture.py -v

# 4. Run full test suite:
.\.venv\Scripts\python.exe -m pytest -q
```
