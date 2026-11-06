## 2026-11-06T07:49:25Z

You are teamwork_worker assigned to Milestone 1: PostgreSQL Driver and Schema DDL.
Your working directory is: d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\worker_m1
You MUST read: d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\ORIGINAL_REQUEST.md before starting work.

Also read:
- d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\PROJECT.md
- d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\spec_miner_survey\handoff.md
- docs/superpowers/plans/2026-11-06-supabase-cache-architecture.md (Task 1)
- database/migrations.py

Write Ownership:
You EXCLUSIVELY own and may modify:
- requirements.txt
- database/pg_schema.sql
- tests/test_pg_schema.py
Do NOT modify any other files.

MANDATORY INTEGRITY WARNING:
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A teamwork_auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

Scope & Tasks:
1. Add `psycopg[binary]>=3.1.18` to requirements.txt and install it into .venv if needed.
2. Write unit tests in `tests/test_pg_schema.py` asserting:
   - File `database/pg_schema.sql` exists.
   - All 22 tables are defined with `CREATE TABLE IF NOT EXISTS`:
     "admin_users", "settings", "channels", "categories", "flash_keywords",
     "sent_deals", "channel_deliveries", "jobs", "job_channels",
     "delivery_receipts", "credential_checks", "runtime_state", "audit_events",
     "category_query_variants", "category_sibling_state", "category_attempt_state",
     "search_tasks", "tree_metadata", "publication_claims", "search_target_state",
     "search_task_context", "schema_version"
   - Schema version seed statement exists: `schema_version` seeded with version 4.
   - Table columns, primary keys, and identity constraints match specifications in `spec_miner_survey/handoff.md`.
3. Create `database/pg_schema.sql`:
   - Define all 22 tables with complete columns, constraints, foreign keys (`ON DELETE CASCADE` where applicable), and indexes as detailed in `spec_miner_survey/handoff.md`.
   - Use `BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY` for auto-incrementing integer IDs.
   - Use `DOUBLE PRECISION` for floating-point epoch timestamps (`REAL` in SQLite).
   - Use `TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP` for timestamps.
   - Seed `schema_version`: `INSERT INTO schema_version (version, description) VALUES (4, 'Supabase baseline at Schema Version 4') ON CONFLICT (version) DO NOTHING;`
4. Run tests using `.\.venv\Scripts\python.exe -m pytest tests/test_pg_schema.py -v`.
5. Run existing tests to verify zero regressions: `.\.venv\Scripts\python.exe -m pytest -q`.

Output:
Write your completion report to d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\worker_m1\handoff.md.
Include all test execution commands and results.
Update d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\worker_m1\progress.md.
Send a message when complete.
