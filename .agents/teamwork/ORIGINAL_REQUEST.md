# Original User Request

## Approved Task Prompt — 2026-11-06T07:37:00Z

Implement the Supabase PostgreSQL + Fast Local Cache Architecture for the Telegram Deal Hunter Bot for production deployment according to the design specification and implementation plan. Do it step by step, each step reviewed with code-review.

Integrity mode: development

Reference material:
- Implementation plan: docs/superpowers/plans/2026-11-06-supabase-cache-architecture.md
- Design specification: docs/superpowers/specs/2026-11-06-supabase-cache-architecture-design.md

## Verification Resources
- Existing test suite of 393 pytest unit/integration tests (`pytest`)
- Implementation plan tests and criteria in docs/superpowers/plans/2026-11-06-supabase-cache-architecture.md

## Requirements

### R1. Dual-Engine Database Architecture & Schema
Implement dual-engine database support in `database/engine.py` connecting to Supabase PostgreSQL when `SUPABASE_DB_URL` or `DATABASE_URL` is set (enforcing `sslmode=require`) or falling back to local SQLite, with query translation from SQLite `?` to PostgreSQL `%s`. Add psycopg dependency (`psycopg[binary]>=3.1.18`) to `requirements.txt` and define all 22 tables at schema version 4 in `database/pg_schema.sql`.

### R2. Authoritative In-Memory Fast Cache & Manager Integration
Implement `database/cache.py` to maintain an authoritative in-memory cache for categories, settings, and 30-day delivery receipts, eliminating remote network roundtrips during scraping duplicate checks. Integrate cache and engine operations into `database/db_manager.py` and `database/outbox.py`.

### R3. Distributed Advisory Locking & Encrypted Session Sync
Update `runtime_lock.py` to acquire PostgreSQL advisory locks (`pg_try_advisory_lock`) when connected to Supabase, while preserving local file locking for SQLite. Implement encrypted Telethon `StringSession` storage in the database `settings` table using Fernet AES-256 encryption, with graceful diagnostic logging and fallback on decryption failure.

### R4. SQLite to Supabase Migration Utility
Create `scripts/migrate_to_supabase.py` CLI to migrate existing SQLite data into Supabase PostgreSQL in dependency order with batching, validation, and dry-run support.

### R5. Step-by-Step Implementation, Code Review & Zero Regressions
Implement the system step-by-step according to the implementation plan, performing code review after each step. Run automated tests locally using mocks and SQLite fallback without requiring a live remote database; all 393 existing tests must pass with zero regressions alongside new unit and integration tests.

## Acceptance Criteria

### Schema & Dual-Engine Adapter
- [ ] `psycopg[binary]>=3.1.18` is added to `requirements.txt`.
- [ ] `database/pg_schema.sql` defines all 22 tables at schema version 4 with constraints and indexes.
- [ ] `database/engine.py` provides `get_db_connection()`, `get_db_cursor()`, `translate_query()`, and `is_postgres()`.
- [ ] PostgreSQL connections enforce `sslmode=require`.
- [ ] SQLite `?` query parameter placeholders are translated to `%s` in PostgreSQL mode while properly handling literal `%` signs.
- [ ] Database connection pool retries cleanly on transient network disconnections.

### Fast Local Cache & Database Integration
- [ ] `database/cache.py` caches categories, settings, and 30-day delivery receipts in memory.
- [ ] Scraping deduplication checks (`is_link_already_sent` and `is_product_delivered_to_channel`) resolve in-memory with zero remote network calls.
- [ ] `database/db_manager.py` and `database/outbox.py` route queries through the unified engine adapter.

### Distributed Locking & Session Synchronization
- [ ] `runtime_lock.py` acquires distributed lock via `pg_try_advisory_lock` in PostgreSQL mode and local file lock in SQLite mode.
- [ ] When another instance holds the lock, execution exits cleanly with an informative message.
- [ ] Telethon `StringSession` is encrypted with Fernet AES-256 before persistence to the `settings` table.
- [ ] Graceful fallback occurs with a diagnostic log if `StringSession` decryption fails.

### Migration Tool & Test Verification
- [ ] `scripts/migrate_to_supabase.py` migrates SQLite tables to PostgreSQL in dependency order and supports `--dry-run`.
- [ ] All 393 existing tests pass with 100% success on SQLite.
- [ ] New unit and integration tests verify the dual-engine adapter, cache, advisory locking, session sync, and migration CLI using mocks and local testing.
