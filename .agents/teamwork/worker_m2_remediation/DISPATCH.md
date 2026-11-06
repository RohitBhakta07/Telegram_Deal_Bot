## 2026-11-06T08:34:07Z
You are teamwork_worker assigned to Milestone 2 Remediation (Iteration 2).
Your working directory is: d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\worker_m2_remediation
You MUST read: d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\ORIGINAL_REQUEST.md before starting work.

Also read:
- d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\PROJECT.md
- d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\DEAD_ENDS.md
- d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\reviewer_m2_1\handoff.md
- d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\reviewer_m2_2\handoff.md
- database/engine.py
- tests/test_database_engine.py

Write Ownership:
You EXCLUSIVELY own and may modify:
- database/engine.py
- tests/test_database_engine.py
- You may remove or clean up temporary review file tests/test_m2_adversarial.py if present.
Do NOT modify any other files.

MANDATORY INTEGRITY WARNING:
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A teamwork_auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

Detailed Tasks:
1. Fix Generator Exception Safety in database/engine.py:
   - In get_db_connection(): Connection acquisition retry loop MUST ONLY wrap acquiring the connection object. Once acquired, `yield conn` must be OUTSIDE any loop!
   - In get_db_cursor(): Acquire connection using `get_db_connection()`. Open cursor: `cur = conn.cursor()`. Execute:
     ```python
     try:
         yield cur
         conn.commit()
     except Exception:
         conn.rollback()
         raise
     finally:
         cur.close()
     ```
     The `yield` must NEVER be inside any retry loop! When the caller raises any exception (e.g. `sqlite3.OperationalError` or query error) inside the caller's `with` block, the exception must propagate cleanly to caller without `RuntimeError: generator didn't stop after throw()`.
2. Fix Whitespace URL Shadowing:
   - In `is_postgres()` and `get_postgres_url()`: Strip values before evaluating truthiness so that `SUPABASE_DB_URL="   "` does not shadow a valid `DATABASE_URL`.
3. Update `connect_postgres(*args, **kwargs)`: Accept `**kwargs` and pass them to `psycopg.connect(...)`.
4. Update `reset_pool()`: Close and reset `_sqlite_cache` thread-local connection in addition to `_pg_pool`.
5. Remove temporary test file `tests/test_m2_adversarial.py` if present.
6. Add unit tests in `tests/test_database_engine.py` testing:
   - Caller exceptions inside `get_db_cursor()` and `get_db_connection()` propagate without `RuntimeError`.
   - Whitespace `SUPABASE_DB_URL` does not shadow `DATABASE_URL`.
   - `connect_postgres()` accepts `**kwargs`.
   - SQLite cache resets on `reset_pool()`.
7. Verify all tests:
   - `.\.venv\Scripts\python.exe -m pytest tests/test_database_engine.py -v`
   - `.\.venv\Scripts\python.exe -m pytest tests/test_e2e_architecture.py -v`
   - `.\.venv\Scripts\python.exe -m pytest -q` (Full project suite must be 100% green).

Output:
Write your report to d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\worker_m2_remediation\handoff.md.
Update d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\worker_m2_remediation\progress.md.
Send a message when complete.
