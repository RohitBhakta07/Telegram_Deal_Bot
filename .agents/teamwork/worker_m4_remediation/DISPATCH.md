## 2026-11-06T10:11:35Z
You are the Remediation Worker for Milestone 4 (Iteration 2): DB Manager & Outbox Integration in the Supabase PostgreSQL + Fast Local Cache Architecture project.

Your Working Directory: d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\worker_m4_remediation
Mandatory Reference: d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\ORIGINAL_REQUEST.md
Also refer to:
- d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\PROJECT.md
- Gate Status: d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\orchestrator\GATE_STATUS.md
- Reviewer 1 report: d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\reviewer_m4_1\handoff.md
- Reviewer 2 report: d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\reviewer_m4_2\handoff.md
- Challenger 1 report: d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\challenger_m4_1\handoff.md
- Challenger 2 report: d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\challenger_m4_2\handoff.md
- Auditor report: d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\auditor_m4\handoff.md

MANDATORY INTEGRITY WARNING:
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A teamwork_auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

Your Files to Own and Edit:
- `database/db_manager.py`
- `database/outbox.py`
- `tests/test_db_manager.py`

Required Actionable Fixes:
1. Double Query Translation:
   In `database/db_manager.py`, in `_PGCursorProxy.execute(sql, params=None)` and `executemany()`:
   Currently `_t(sql)` translates `?` to `%s`, and then `_PGCursorProxy.execute()` translates `sql` again via `engine.translate_query()`, converting `%s` to `%%s` which psycopg rejects because it leaves 0 parameter placeholders.
   Fix: In `_PGCursorProxy`, only translate if `?` is in `sql` (or if it hasn't been translated yet), or make `_t()` the primary translation path and don't re-translate `%s` into `%%s`. Test that parameterized queries execute cleanly in PostgreSQL mode without raising `ProgrammingError: the query has 0 placeholders`.

2. Outbox Connection Pool Leak:
   In `database/outbox.py`, across ALL 18 database functions that call `conn = db_manager._get_connection()`:
   Ensure connections are closed properly using either `try: ... finally: conn.close()` or `with db_manager._get_connection() as conn:`. Also verify that `_PGConnectionProxy` implements `__enter__` and `__exit__` properly (calling `close()` / `putconn` on exit).
   Verify that consecutive outbox calls do NOT leak connections from `engine.get_pool()` (pool `max_size=10`).

3. Connection Rollback on Close:
   In `database/db_manager.py`, inside `_PGConnectionProxy.close()`:
   Ensure `self._conn.rollback()` is safely called (inside a try-except block) before calling `self._pool.putconn(self._conn)`. This ensures failed/aborted transactions do not poison the pool with `TransactionStatus.INERROR`.

4. Fix `is_link_already_sent()` in PostgreSQL Mode:
   In `database/db_manager.py`:
   When `save_deal()` is called without `channel_id` (or when legacy deals are loaded from `sent_deals`), delivery is recorded under channel `""`.
   In `is_link_already_sent(original_link)`:
   Check `cache.is_delivered(pkey, "")` FIRST. If True, return True immediately!
   Then, if active channels exist, check `all(cache.is_delivered(pkey, ch_id) for ch_id in channel_ids)`.
   In SQLite mode, also check `cache.is_delivered(pkey, "")` before falling back to database query.

5. Syntax Error on `database/outbox.py:850`:
   Fix the misplaced closing parenthesis:
   Change `cur.execute(_t("DELETE FROM publication_claims WHERE product_key = ? AND channel_id = ?", (product_key, ch_str)))`
   to `cur.execute(_t("DELETE FROM publication_claims WHERE product_key = ? AND channel_id = ?"), (product_key, ch_str))`.

6. Write-Through on Claim Suppression:
   In `database/outbox.py`, in `resolve_claim(action="suppress")`:
   Add `FastCache.record_delivery(product_key, ch_str)` (using `get_fast_cache().record_delivery(product_key, ch_str)`).

7. Normalize `TRACKING_QUERY_PARAMS` to Lowercase:
   In `database/outbox.py`, change camelCase keys like `"affExtParam1"` and `"affExtParam2"` to lowercase `"affextparam1"`, `"affextparam2"`.

8. Invalidate / Synchronize Channels in FastCache:
   In `database/db_manager.py`, in `add_channel()` and `delete_channel()`, reload active channels into `FastCache.set_setting("_active_channels", ...)`.

9. Dead Code Cleanup:
   In `database/outbox.py:get_unresolved_claims()`, remove the duplicate unreachable return statement (lines 891-902).

10. Test Verification:
    In `tests/test_db_manager.py`, add regression test cases verifying:
    - Double translation does not occur (parameterized query executes with `%s`).
    - Outbox connection pool does not leak connections across repeated calls.
    - `is_link_already_sent()` identifies deals saved with `save_deal(..., channel_id=None)` and preloaded legacy deals in PostgreSQL mode.
    - `resolve_claim(action="suppress")` executes without error and records delivery in FastCache.
    Run `pytest` to confirm 100% pass across all unit, integration, and E2E tests (545+ tests, zero regressions).

Write your completion report in:
d:\Development\08_GitHub_Repos\Telegram_Deal_Bot\.agents\teamwork\worker_m4_remediation\handoff.md
Then send a message back to the orchestrator with your results and test outcomes.

## 2026-11-06T10:25:09Z
**Context**: Milestone 4 Remediation Implementation
**Content**: Please provide a brief status update on your progress across the remediation fixes and test additions.
**Action**: If you are in the middle of editing or running tests, continue and let us know your current step.

## 2026-11-06T10:36:57Z
**Context**: Milestone 4 Test Isolation Diagnosis
**Content**: We noticed tests in `test_audit_regressions.py` are failing/erroring because the user recently added a live `SUPABASE_DB_URL` to `.env`. `tests/conftest.py` ensures session-wide pytest isolation, but currently does not clear `SUPABASE_DB_URL` or `DATABASE_URL` from `os.environ`.
Per Requirement R5, automated tests must run locally against SQLite fallback without requiring a live remote database.
**Action**: In `tests/conftest.py`, add `os.environ.pop("SUPABASE_DB_URL", None)` and `os.environ.pop("DATABASE_URL", None)` (before `from database import db_manager` and `db_manager.init_db()`), so that the test suite runs in isolated SQLite mode by default, and PostgreSQL tests use explicit mocks/monkeypatching. Then rerun the test suite.
