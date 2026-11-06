## 2026-11-06T08:08:28Z
[Message] timestamp=2026-11-06T08:08:28Z sender=d2e57ced-2656-41f6-a852-be9e70aeebae priority=MESSAGE_PRIORITY_HIGH content=You are teamwork_worker assigned to Milestone 2: Database Adapter & Query Translation Layer.
Your working directory is: d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\worker_m2
You MUST read: d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\ORIGINAL_REQUEST.md before starting work.

Also read:
- d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\PROJECT.md
- d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\explorer_survey_db\handoff.md
- docs/superpowers/plans/2026-11-06-supabase-cache-architecture.md (Task 2)
- database/db_manager.py

Write Ownership:
You EXCLUSIVELY own and may modify:
- database/engine.py
- tests/test_database_engine.py
Do NOT modify any other files.

MANDATORY INTEGRITY WARNING:
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A teamwork_auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

Scope & Tasks:
1. Following TDD, write failing tests in `tests/test_database_engine.py`:
   - Backend selection: `is_postgres()` returns False when `SUPABASE_DB_URL` and `DATABASE_URL` are unset; returns True when either is set.
   - SSL mode: PostgreSQL connections enforce `sslmode=require`.
   - Query parameter translation: `translate_query("SELECT * FROM categories WHERE id = ? AND name = ?", "postgres") == "SELECT * FROM categories WHERE id = %s AND name = %s"`.
   - Query literal preservation: `translate_query("SELECT * FROM deals WHERE title LIKE '%%deal%%' AND discount > ?", "postgres")` properly preserves `%` signs for psycopg without syntax errors. Also handle `LIKE 'http://%'`.
   - Dialect normalization: `translate_query("SELECT DATE('now')", "postgres")` converts to `SELECT CURRENT_DATE`; `BEGIN IMMEDIATE` converts to `BEGIN`.
   - Connection & cursor management: `get_db_connection()`, `get_db_cursor()` context manager with commit/rollback and retry on transient disconnect.
2. Implement `database/engine.py`:
   - Unified connection and cursor factory.
   - Detect PostgreSQL via `SUPABASE_DB_URL` / `DATABASE_URL`. Ensure `sslmode=require` is present in connection parameters.
   - Connection pool using `psycopg_pool.ConnectionPool` with automatic reconnect on broken connection, or fallback to SQLite thread-local connection.
   - Robust `translate_query(sql: str, backend: str = "postgres") -> str`.
   - Context manager `get_db_cursor()`.
3. Run tests using `.\.venv\Scripts\python.exe -m pytest tests/test_database_engine.py -v`.
4. Run E2E tests: `.\.venv\Scripts\python.exe -m pytest tests/test_e2e_architecture.py -v`.
5. Run full test suite to guarantee 100% pass with zero regressions: `.\.venv\Scripts\python.exe -m pytest -q`.

Output:
Write your completion report to d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\worker_m2\handoff.md.
Include all test execution commands and results.
Update d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\worker_m2\progress.md.
Send a message when complete.
