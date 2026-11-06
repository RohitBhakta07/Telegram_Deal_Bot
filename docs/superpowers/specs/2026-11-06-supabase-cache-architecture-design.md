# Design Specification: Supabase PostgreSQL + Fast Local Cache Architecture

**Date:** 2026-11-06  
**Status:** Approved for Implementation Planning  
**Target File:** `docs/superpowers/specs/2026-11-06-supabase-cache-architecture-design.md`

---

## 1. Intent and The Why

The Deal Hunter Bot currently stores all configuration, categories, keywords, channels, outbox jobs, and publication history in a local SQLite database (`database/bot_data.db`). 

When switching machines or cloning to another laptop, this data is lost or trapped on the original machine, requiring manual re-entry of categories, channels, and causing the risk of duplicate deal postings because historical records are missing.

The goal is to implement **Approach 1**: a unified database engine supporting **Supabase PostgreSQL** with an in-memory/local **fast cache layer**, enabling instant multi-laptop portability with zero security compromise. On any new laptop, entering the Supabase connection string and master encryption key instantly connects to the central data, loads the cache, and allows continuous posting without downtime or duplicated work.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- **Multi-Device Portability:** Running the bot on any laptop with the same `SUPABASE_DB_URL` and `ENCRYPTION_KEY` instantly accesses all existing categories, channels, and post history.
- **Sub-Millisecond Performance (Authoritative Fast Cache):** Scraper duplicate checks (`is_link_already_sent` and `is_product_delivered_to_channel`) and frequent category/keyword lookups must hit a local in-memory cache to eliminate cloud network latency during deal scraping.
- **Write-Through Synchronization:** Any updates from the web dashboard (adding/editing categories, changing settings, deleting channels) or new deals posted update Supabase in real-time and refresh the local cache.
- **Strict Zero-Compromise Security:**
  - All database traffic to Supabase must enforce TLS/SSL (`sslmode=require`).
  - Sensitive credentials (Telegram Bot Token, API ID, API Hash, ExtraPe credentials) must remain encrypted using **Fernet AES-256** before storage in Supabase. Even database administrators on Supabase cannot see raw secrets.
- **Distributed Worker Lease:** Use PostgreSQL advisory locking (`pg_try_advisory_lock`) in `runtime_lock.py` so if Laptop A is actively scraping/posting, launching on Laptop B alerts the user and prevents split-brain duplicate postings.
- **Telethon StringSession Portability:** Store the Fernet-encrypted Telethon `StringSession` in the `settings` table so switching to a new laptop does not require copying binary `.session` files or re-entering Telegram OTP.
- **Dual-Engine Fallback:** If `SUPABASE_DB_URL` is omitted, the bot runs transparently on local SQLite so that offline local development, CI/CD GitHub Actions, and unit tests continue to pass 100%.
- **Seamless Data Migration Script:** A dedicated utility (`scripts/migrate_to_supabase.py`) to safely migrate existing SQLite state into Supabase.

### Non-Goals
- Multi-tenant user registration / public SaaS signup (this remains a personal bot for one operator).
- Moving scraping or Telethon userbot compute to Supabase Edge Functions (scraping requires Playwright Chromium and persistent TCP MTProto connections, which continue running on the host machine).

### Anti-Goals
- Never store plaintext API tokens or session keys in Supabase tables.
- Never block high-frequency scraping loops on sequential remote network database roundtrips.
- Never break backward compatibility with the existing 393-test test suite.

---

## 3. Constraints
- **Python Version:** 3.11 - 3.15.
- **Driver Compatibility:** Pure Python / multi-platform wheel support for PostgreSQL (`psycopg` v3 with binary or fallback).
- **Network Resilience:** Supabase session/transaction pooler support (port 6543 / 5432) with automatic reconnect on transient network drops.

---

## 4. Approaches Considered

1. **Approach 1: Supabase Direct PostgreSQL + Smart In-Memory Cache (SELECTED)**
   - *Architecture:* Direct connection to Supabase PostgreSQL with connection pooling. A thread-safe, write-through caching layer caches categories, channel configurations, and recent sent deal signatures.
   - *Trade-offs:* Requires internet connection while running (already required for scraping Flipkart and posting to Telegram). Delivers immediate consistency, sub-millisecond local reads, and robust ACID outbox transactions.
2. **Approach 2: Supabase REST API (`supabase-py`) + Local SQLite Replica**
   - *Trade-offs:* High synchronization complexity, eventual consistency conflicts on outbox queue, and PostgREST payload limits during large batch operations. Dropped.
3. **Approach 3: Local SQLite Primary with Periodic Sync Script**
   - *Trade-offs:* State is not real-time. If one machine halts unexpectedly, the latest deal history is stranded. Dropped.

---

## 5. Architectural Specification

### 5.1 Database Adapter Layer (`database/engine.py`)
Introduce a database abstraction that unifies query execution across PostgreSQL and SQLite:
- Detects database backend via `DATABASE_URL` or `SUPABASE_DB_URL`:
  - If set: connects via `psycopg` to PostgreSQL.
  - If unset: connects via `sqlite3` to `bot_data.db`.
- Normalizes parameter markers (`%s` for Postgres vs `?` for SQLite) via a query translator or unified helper.
- Normalizes dialect syntax:
  - `INSERT ... ON CONFLICT DO NOTHING` / `DO UPDATE`.
  - Timestamp functions (`CURRENT_TIMESTAMP`).
  - Row factory producing dictionary/tuple accessible rows.

### 5.2 Schema Provisioning Strategy (`database/pg_schema.sql`)
- Static baseline script (`database/pg_schema.sql` at Schema Version 4) defining all 22 tables with native PostgreSQL types (`BIGINT GENERATED ALWAYS AS IDENTITY`, `TIMESTAMPTZ`, foreign keys, indexes).
- Existing SQLite migrations in `database/migrations.py` remain intact for SQLite backwards compatibility.
- Supabase initialization sets `schema_version = 4`.

### 5.3 Local Fast Cache Architecture (`database/cache.py`)
Thread-safe LRU/TTL cache residing in application memory:
- **`CategoryCache`**:
  - Preloaded at startup from Supabase.
  - Cached for reads by scheduler and scraper.
  - Write-through: whenever a category is created, edited, reordered, or deleted, the DB write executes and the cache updates instantly.
- **`DeduplicationCache`**:
  - Preloaded from `delivery_receipts` (mapping `product_key -> set of channel_ids`) and `sent_deals` for the retention window.
  - Authoritative in memory during scraping: unposted deals are identified in < 0.05ms without remote network roundtrips.
  - When posting: newly delivered deals immediately register in the in-memory cache and write to Supabase.
- **`SettingsCache`**:
  - Runtime configurations, channel mappings, and encrypted settings cached with write-through invalidation.

### 5.4 Distributed Worker Exclusivity (`runtime_lock.py`)
- If using Supabase, `runtime_lock.py` acquires a PostgreSQL advisory lock (`pg_try_advisory_lock(0x4445414C)` - 'DEAL').
- If another laptop is already running `main.py`, startup halts safely with an explicit message: "Another Deal Hunter instance is currently active on this database."

### 5.5 Telethon StringSession Portability
- `login_userbot.py` generates and saves a Fernet-encrypted Telethon `StringSession` to the `settings` table (`telethon_string_session`).
- When launching on a new laptop, `extrape_agent.py` loads the StringSession from the database, eliminating the need to transfer local `.session` files.

### 5.6 Migration Utility (`scripts/migrate_to_supabase.py`)
A non-destructive script that:
1. Connects to the local SQLite database.
2. Connects to the remote Supabase PostgreSQL database.
3. Initializes remote tables via `database/pg_schema.sql`.
4. Copies all rows from SQLite to Supabase in foreign-key dependency order.
5. Verifies row counts between SQLite and Supabase to guarantee 100% data integrity.

---

## 6. Verification and Testing Plan
- **Unit & Integration Tests:**
  - Mocked and SQLite fallback tests to ensure all existing 393 pytest cases remain green.
  - Dedicated Supabase adapter tests covering query translation, connection pool resilience, advisory locks, and cache write-through validity.
- **Live Verification:**
  - Test migration of categories, admin user, settings, and sent deals.
  - Verify dashboard category CRUD operations reflect immediately in cache and Supabase.
