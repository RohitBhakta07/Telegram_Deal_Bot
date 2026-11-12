# TEST_INFRA: Supabase PostgreSQL + Fast Local Cache Architecture

## 1. Architecture Overview

The End-to-End (E2E) Test Suite validates the Supabase PostgreSQL + Fast Local Cache Architecture across 4 rigorous tiers. The architecture transitions the Telegram Deal Hunter Bot from a single-machine SQLite database (`database/bot_data.db`) to a cloud-backed Supabase PostgreSQL instance with an in-memory fast caching layer, distributed advisory locks, encrypted Telethon StringSession synchronization, and a zero-downtime migration pipeline.

```
+---------------------------------------------------------------------------------------+
|                                    E2E TEST SUITE                                     |
|                             tests/test_e2e_architecture.py                            |
+---------------------------------------------------------------------------------------+
        |                                   |                                   |
        v                                   v                                   v
+------------------+             +--------------------+             +-------------------+
|  Tier 1: Feature |             |  Tier 2: Boundary  |             |   Tier 3 & 4:     |
|     Coverage     |             |   & Corner Cases   |             | Cross & Scenarios |
+------------------+             +--------------------+             +-------------------+
        |                                   |                                   |
        v                                   v                                   v
+---------------------------------------------------------------------------------------+
|                                ARCHITECTURAL TARGETS                                  |
|                                                                                       |
|  - Driver & Schema DDL (`requirements.txt`, `database/pg_schema.sql`)                 |
|  - Unified Engine & Query Translator (`database/engine.py`)                           |
|  - Authoritative In-Memory Fast Cache (`database/cache.py`)                           |
|  - Data Access & Outbox Integration (`database/db_manager.py`, `database/outbox.py`)   |
|  - Distributed Worker Advisory Locking (`runtime_lock.py`)                            |
|  - Encrypted Session Cloud Sync (`secret_store.py`, `login_userbot.py`, `extrape`)    |
|  - Migration Utility & Topological Sorter (`scripts/migrate_to_supabase.py`)          |
+---------------------------------------------------------------------------------------+
```

---

## 2. Testing Methodology

### 2.1 Opaque-Box E2E Testing
Tests validate external observable behavior, interface contracts, and invariants rather than private internal implementation details. All assertions verify concrete outputs: return values, exception types and messages, SQL translations, cache hits/misses, encryption ciphertexts, and database row states.

### 2.2 Clean Mocking of Cloud PostgreSQL
In testing environments where a live remote Supabase PostgreSQL cluster is not provisioned, tests utilize clean, decoupled mocks for PostgreSQL connection pools (`psycopg_pool.ConnectionPool`), connections, and cursors. These mocks accurately emulate PostgreSQL protocol behaviors:
- Parameter substitution (`%s`)
- Transaction commit / rollback semantics
- Session-level advisory locks (`SELECT pg_try_advisory_lock(...)`)
- SSL mode enforcement (`sslmode=require`)
- Connection retry on transient `OperationalError`

### 2.3 Native SQLite Fallback Verification
Whenever `SUPABASE_DB_URL` and `DATABASE_URL` are unset or empty, the system falls back transparently to local SQLite. Tests exercise real, in-memory or on-disk SQLite databases to verify that existing database managers, outbox processing, and category hierarchies function with zero regression.

### 2.4 Progressive Testability Harness
The test suite implements progressive testability. Tests dynamically bind to production modules (`database.engine`, `database.cache`, `scripts.migrate_to_supabase`) as milestones land. In development tracks where earlier milestones are active, spec-compliant contract adapters guarantee the test suite compiles and runs cleanly, validating both baseline functionality and specification conformance.

---

## 3. 4-Tier Test Suite Structure

| Tier | Focus | Scope & Objectives |
|------|-------|--------------------|
| **Tier 1** | **Feature Coverage** | Validates every feature from the `PROJECT.md` Feature Inventory independently (driver, schema DDL, dual engine selection, query parameter translation, connection pooling, fast cache deduplication, category write-through, advisory locking, encrypted session storage, migration ordering). |
| **Tier 2** | **Boundary & Corner Cases** | Stress-tests critical failure boundaries: literal `%` wildcards in `LIKE` queries, missing/empty environment variables, corrupted session decryption fallback, advisory lock contention, cache misses during scraping rounds, and transient network reconnection retries. |
| **Tier 3** | **Cross-Feature Interactions** | Exercises multi-component coordination: cache write-through during category mutation and outbox delivery, advisory lock acquisition combined with translated query execution, and migration topological sorting with sequence reset. |
| **Tier 4** | **Real-World Scenarios** | Simulates complete multi-laptop end-to-end operational scenarios: exclusive single-worker startup (Laptop A locks, Laptop B halts), sub-millisecond scraping deduplication (<0.05ms) across batches, and passwordless Telegram userbot restoration via encrypted StringSession. |

---

## 4. Feature Inventory Mapping

| # | Feature Inventory Item | Milestone | Tier | Test Function in `tests/test_e2e_architecture.py` |
|---|------------------------|-----------|------|---------------------------------------------------|
| 1 | psycopg Driver Dependency | M1 | Tier 1 | `test_tier1_psycopg_driver_dependency` |
| 2 | PostgreSQL Schema DDL (22 tables) | M1 | Tier 1 | `test_tier1_pg_schema_coverage_and_types` |
| 3 | Schema Syntax & Constraints | M1 | Tier 1 | `test_tier1_pg_schema_constraints_and_indexes` |
| 4 | Backend Detection & SSL Enforcement | M2 | Tier 1 | `test_tier1_dual_engine_selection_and_ssl` |
| 5 | Query Parameter Translation | M2 | Tier 1 | `test_tier1_query_parameter_translation` |
| 6 | Database Connection & Cursor Helpers | M2 | Tier 1 | `test_tier1_database_cursor_lifecycle` |
| 7 | In-Memory Fast Cache | M3 | Tier 1 | `test_tier1_fast_cache_deduplication` |
| 8 | Sub-Millisecond Deduplication (<0.05ms) | M3 | Tier 1 | `test_tier1_submillisecond_deduplication_latency` |
| 9 | Cache Preloading & Invalidation | M3 | Tier 1 | `test_tier1_cache_category_invalidation` |
| 10 | DB Manager Adapter Integration | M4 | Tier 1 | `test_tier1_db_manager_engine_routing` |
| 11 | DB Manager Deduplication Caching | M4 | Tier 1 | `test_tier1_db_manager_dedup_caching` |
| 12 | Outbox Engine & Cache Integration | M4 | Tier 1 | `test_tier1_outbox_cache_integration` |
| 13 | Distributed Advisory Lock (Postgres) | M5 | Tier 1 | `test_tier1_distributed_advisory_lock_postgres` |
| 14 | Local File Lock Fallback (SQLite) | M5 | Tier 1 | `test_tier1_local_file_lock_fallback_sqlite` |
| 15 | Secret Store Credential Aliases | M6 | Tier 1 | `test_tier1_secret_store_credential_aliases` |
| 16 | Telethon StringSession Cloud Save | M6 | Tier 1 | `test_tier1_string_session_cloud_save` |
| 17 | Telethon StringSession Cloud Restore | M6 | Tier 1 | `test_tier1_string_session_cloud_restore` |
| 18 | Migration Foreign-Key Order | M7 | Tier 1 | `test_tier1_migration_topological_ordering` |
| 19 | Migration CLI Tool & Dry Run | M7 | Tier 1 | `test_tier1_migration_cli_dry_run` |
| 20 | Full System Regression Verification | M8 | Tier 1 | `test_tier1_sqlite_backward_compatibility` |
| 21 | Literal % signs in LIKE queries | M2 | Tier 2 | `test_tier2_literal_percent_signs_in_like_queries` |
| 22 | Missing or empty environment variables | M2 | Tier 2 | `test_tier2_missing_or_empty_env_vars` |
| 23 | Corrupt session decryption fallback | M6 | Tier 2 | `test_tier2_corrupt_session_decryption_fallback` |
| 24 | Advisory lock conflict handling | M5 | Tier 2 | `test_tier2_advisory_lock_conflict_raises_error` |
| 25 | Cache miss during scraping (zero network) | M3 | Tier 2 | `test_tier2_cache_miss_zero_remote_calls` |
| 26 | Transient network reconnection retry | M2 | Tier 2 | `test_tier2_transient_network_reconnection` |
| 27 | Cache write-through + outbox delivery | M3/M4 | Tier 3 | `test_tier3_cache_write_through_and_outbox` |
| 28 | Lock acquisition + translated queries | M2/M5 | Tier 3 | `test_tier3_lock_acquisition_with_query_translation` |
| 29 | Migration FK ordering + sequence reset | M1/M7 | Tier 3 | `test_tier3_migration_fk_order_and_sequence_reset` |
| 30 | Dual-engine transaction rollback | M2/M4 | Tier 3 | `test_tier3_dual_engine_transaction_rollback` |
| 31 | Multi-laptop startup lock exclusivity | M5 | Tier 4 | `test_tier4_multi_laptop_startup_lock_exclusivity` |
| 32 | Scraping deduplication without remote DB | M3/M4 | Tier 4 | `test_tier4_multi_laptop_deal_posting_and_cache_dedup` |
| 33 | Multi-laptop StringSession restoration | M6 | Tier 4 | `test_tier4_multi_laptop_string_session_restore` |

---

## 5. Running the Test Suite

### 5.1 Run Command
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_e2e_architecture.py -v
```

### 5.2 Test Environment Configuration
- **SQLite Fallback Mode (Default):**
  Ensure `SUPABASE_DB_URL` and `DATABASE_URL` are not set.
- **PostgreSQL Simulation Mode:**
  Tests simulate PostgreSQL behavior via clean mock contexts without requiring external network connectivity or cloud credentials.
