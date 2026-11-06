# Review & Adversarial Challenge Report — Milestone 4: DB Manager & Outbox Integration

**Reviewer**: Reviewer 2 (`reviewer_m4_2`)  
**Verdict**: **REQUEST_CHANGES**  
**Overall Risk Assessment**: **CRITICAL**

---

## 1. Observation

### Observation 1.1: Complete Absence of Connection Closing in `database/outbox.py`
In `database/outbox.py`, `conn = db_manager._get_connection()` is called in 18 distinct locations, but `conn.close()` is **never** called in any of them, nor is a context manager used:
1. `is_product_delivered_to_channel` (line 86)
2. `is_product_delivered_or_active` (line 123)
3. `enqueue_job` (line 204)
4. `claim_next_job` (line 237)
5. `mark_attempt` (line 301)
6. `finish_attempt` (line 323)
7. `recover_interrupted_attempts` (line 445)
8. `resolve_unknown_delivery` (line 491)
9. `get_job` (line 515)
10. `purge_old_jobs` (line 575)
11. `claim_channel` (line 627)
12. `mark_claim_sending` (line 660)
13. `complete_claim_delivered` (line 684)
14. `release_claim_failed` (line 732)
15. `mark_claim_unknown` (line 753)
16. `recover_interrupted_claims` (line 780)
17. `resolve_claim` (line 820)
18. `get_unresolved_claims` (line 869)

Verbatim reproduction:
```powershell
.\.venv\Scripts\python.exe -c "
from unittest.mock import MagicMock
from database import engine, outbox

class MockPool:
    def __init__(self, capacity=3):
        self.capacity = capacity
        self.checked_out = 0
    def getconn(self):
        if self.checked_out >= self.capacity:
            raise RuntimeError('POOL EXHAUSTION! All connections checked out and not returned.')
        self.checked_out += 1
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_cur.fetchall.return_value = []
        mock_conn.cursor.return_value = mock_cur
        return mock_conn
    def putconn(self, conn):
        self.checked_out -= 1

pool = MockPool(capacity=3)
engine._pg_pool = pool
engine.is_postgres = lambda: True

for i in range(5):
    print(f'Attempt {i+1}...')
    outbox.get_unresolved_claims()
"
```
Output:
```text
Attempt 1...
Attempt 2...
Attempt 3...
Attempt 4...
Traceback: RuntimeError: POOL EXHAUSTION! All connections checked out and not returned.
```

### Observation 1.2: Broken Scraping Deduplication in `is_link_already_sent()` in PostgreSQL Mode
In `database/db_manager.py` (lines 811–816):
```python
    # In PostgreSQL mode: zero-network scraping rule (authoritative in-memory cache)
    if engine.is_postgres():
        chans = cache.get_setting("_active_channels")
        if chans:
            channel_ids = [str(ch[0] if isinstance(ch, (list, tuple)) else ch) for ch in chans]
            return all(cache.is_delivered(pkey, ch_id) for ch_id in channel_ids)
        return cache.is_delivered(pkey, "")
```
And in `save_deal()` (lines 866–869):
```python
    if channel_id:
        cache.record_delivery(pkey, str(channel_id))
    else:
        cache.record_delivery(pkey, "")
```
When `save_deal(title, url, ...)` runs without `channel_id` (the standard bot scraper path), it stores `cache.record_delivery(pkey, "")`. But if active channels exist in `_active_channels`, `is_link_already_sent(url)` evaluates `all(cache.is_delivered(pkey, ch_id) for ch_id in channel_ids)` and ignores `cache.is_delivered(pkey, "")` completely!

Verbatim reproduction:
```powershell
.\.venv\Scripts\python.exe -c "
from unittest.mock import MagicMock
from database import db_manager, engine
from database.cache import get_fast_cache

db_manager._get_connection = MagicMock()
engine.is_postgres = lambda: True

cache = get_fast_cache()
cache.reset()
cache.set_setting('_active_channels', [('@chan1', 'Channel 1')])

url = 'https://www.flipkart.com/item/p/itm123?pid=P123'
db_manager.save_deal('Test Deal', url, 'http://aff', 'General')

sent = db_manager.is_link_already_sent(url)
print('Is link already sent after save_deal in postgres mode?', sent)
"
```
Output:
```text
Is link already sent after save_deal in postgres mode? False
```

### Observation 1.3: `_PGConnectionProxy.close()` Does Not Roll Back Aborted Transactions
In `database/db_manager.py` (lines 52–60):
```python
    def close(self):
        if not self._closed:
            self._closed = True
            try:
                self._pool.putconn(self._conn)
            except Exception:
                pass
```
When a caller uses `try: ... finally: conn.close()` (used in all 32 methods in `db_manager.py`), if an exception occurred in the `try` block, `conn.close()` puts the connection back into the pool **without rolling back**. In PostgreSQL / psycopg 3, this connection remains in `TransactionStatus.INERROR`. The next borrower of that pooled connection immediately crashes with `InFailedSqlTransaction`.

Verbatim reproduction:
```powershell
.\.venv\Scripts\python.exe -c "
from unittest.mock import MagicMock
from database.db_manager import _PGConnectionProxy

mock_conn = MagicMock()
mock_pool = MagicMock()

proxy = _PGConnectionProxy(mock_conn, mock_pool)
try:
    raise ValueError('DB query failure')
finally:
    proxy.close()

print('Was rollback called on mock_conn?', mock_conn.rollback.called)
print('Was putconn called?', mock_pool.putconn.called)
"
```
Output:
```text
Was rollback called on mock_conn? False
Was putconn called? True
```

### Observation 1.4: Channel Cache Stale on `add_channel` and `delete_channel`
In `database/db_manager.py`, `preload_cache()` populates `_active_channels` into `FastCache` at startup (line 245). However, neither `add_channel()` (lines 1009–1020) nor `delete_channel()` (lines 1032–1040) updates or invalidates `_active_channels` in `FastCache`. In PostgreSQL mode, `is_link_already_sent()` reads `cache.get_setting("_active_channels")`, which permanently contains the startup channel list.

### Observation 1.5: Unreachable Duplicate Return in `get_unresolved_claims()`
In `database/outbox.py`, lines 891–902 contain a duplicate copy of the return statement from lines 878–889:
```python
878:     return [
879:         {
880:             "product_key": r[0],
...
889:     ]
890: 
891:     return [
892:         {
893:             "product_key": r[0],
...
901:         for r in cur.fetchall()
902:     ]
```

---

## 2. Logic Chain

1. **Connection Exhaustion (Observation 1.1)**:
   - `database/engine.py` initializes PostgreSQL `psycopg_pool.ConnectionPool` with `max_size=10`.
   - `database/db_manager._get_connection()` calls `pool.getconn()` in PostgreSQL mode.
   - `_PGConnectionProxy` only returns the connection to the pool on `.close()`.
   - In `database/outbox.py`, none of the 18 database functions call `conn.close()`.
   - Therefore, after 10 outbox operations, the pool is completely drained. The 11th operation hangs for 30s and throws `PoolTimeout`.
   - Existing unit tests did not detect this because SQLite mode returns a cached thread-local connection (`_sqlite_cache.conn`), which masks unclosed connections.

2. **Deduplication Bypass (Observation 1.2)**:
   - Acceptance Criterion 3 requires zero-network scraping deduplication where `is_link_already_sent()` returns True for previously posted links.
   - When the bot scraper calls `save_deal(title, url, aff_link)` without a `channel_id`, `save_deal` records `cache.record_delivery(pkey, "")`.
   - In PostgreSQL mode, when channels are registered, `is_link_already_sent()` only queries `all(cache.is_delivered(pkey, ch) for ch in channel_ids)`. It never checks `cache.is_delivered(pkey, "")`.
   - Therefore, `is_link_already_sent()` returns `False` for deals saved via `save_deal()`, causing the bot to repeatedly post identical duplicate deals.

3. **Pool Poisoning on Errors (Observation 1.3)**:
   - `_PGConnectionProxy` implements rollback in `__exit__`, but NOT in `close()`.
   - `database/db_manager.py` does not use `with conn:` context managers; it uses `conn = _get_connection()` with `try: ... finally: conn.close()`.
   - When a statement throws an error (e.g. `psycopg.IntegrityError` in `save_deal` or `record_channel_delivery`), `conn.close()` returns the un-rolled-back connection to the pool.
   - Any future operation borrowing that connection fails immediately with `InFailedSqlTransaction`.

---

## 3. Caveats

- In SQLite mode, the bot functions without immediate crashes because SQLite connections are thread-local singletons and autocommit/rollback behavior differs.
- The bugs manifest specifically in PostgreSQL mode (`engine.is_postgres() == True`).

---

## 4. Conclusion

The implementation has high architectural potential and solid query translation / cache basics, but cannot be approved in its current state due to critical PostgreSQL connection leaks and a broken deduplication logic path.

**Verdict**: **REQUEST_CHANGES**

### Actionable Fixes Required:
1. **Fix `database/outbox.py` Connection Lifecycle**: Ensure every single function in `database/outbox.py` that calls `db_manager._get_connection()` either uses `with db_manager._get_connection() as conn:` or `try: ... finally: conn.close()`.
2. **Fix `is_link_already_sent()` Global Deduplication**: Check `cache.is_delivered(pkey, "")` before or alongside channel checks so that deals recorded via `save_deal()` are recognized as delivered in PostgreSQL mode.
3. **Fix `_PGConnectionProxy.close()` Transaction Reset**: Call `self._conn.rollback()` inside `_PGConnectionProxy.close()` before calling `self._pool.putconn(self._conn)` to ensure aborted transactions are never returned to the pool.
4. **Invalidate Channel Cache on Mutation**: In `add_channel()` and `delete_channel()`, invalidate or update `_active_channels` in `FastCache`.
5. **Clean Up Dead Code**: Remove unreachable duplicate return in `database/outbox.py:get_unresolved_claims()`.
6. **Add Integration Tests**: Add tests verifying that outbox operations and `is_link_already_sent()` in PostgreSQL mode close connections and correctly identify deals saved by `save_deal()`.

---

## 5. Verification Method

To independently verify the fixes:

1. **Verify Connection Pool Resilience**:
   ```powershell
   .\.venv\Scripts\python.exe -c "
   from unittest.mock import MagicMock
   from database import engine, outbox
   class MockPool:
       def __init__(self, capacity=5): self.capacity = capacity; self.checked = 0
       def getconn(self):
           if self.checked >= self.capacity: raise RuntimeError('POOL EXHAUSTED')
           self.checked += 1
           m = MagicMock(); m.cursor.return_value = MagicMock()
           return m
       def putconn(self, c): self.checked -= 1
   pool = MockPool(capacity=3)
   engine._pg_pool = pool
   engine.is_postgres = lambda: True
   for i in range(10):
       outbox.get_unresolved_claims()
   print('Pool test PASSED: checked_out =', pool.checked)
   "
   ```

2. **Verify PostgreSQL Mode `save_deal` + `is_link_already_sent` Deduplication**:
   ```powershell
   .\.venv\Scripts\python.exe -c "
   from unittest.mock import MagicMock
   from database import db_manager, engine
   from database.cache import get_fast_cache
   db_manager._get_connection = MagicMock()
   engine.is_postgres = lambda: True
   cache = get_fast_cache()
   cache.reset()
   cache.set_setting('_active_channels', [('@chan1', 'Channel 1')])
   url = 'https://www.flipkart.com/item/p/itm123?pid=P123'
   db_manager.save_deal('Test Deal', url, 'http://aff', 'General')
   assert db_manager.is_link_already_sent(url) is True, 'Deduplication failed!'
   print('Deduplication test PASSED')
   "
   ```

3. **Verify Full Existing Regression Test Suite**:
   ```powershell
   .\.venv\Scripts\python.exe -m pytest tests/test_db_manager.py tests/test_outbox_recovery.py tests/test_e2e_architecture.py -v
   ```
