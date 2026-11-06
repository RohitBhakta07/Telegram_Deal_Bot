# Handoff Report: Survey of Runtime Locking, Secret Storage, Telethon Userbot Session Persistence, and Testing Landscape

**Author:** teamwork_explorer  
**Date:** 2026-11-06T07:45:00Z  
**Scope:** Application-layer survey covering `runtime_lock.py`, `secret_store.py`, `login_userbot.py`, `userbot/extrape_agent.py`, and `tests/`.

---

## 1. Observation

### 1.1 Runtime Locking (`runtime_lock.py`)
- **File & Lines:** `runtime_lock.py:1-109`
- **Current Behavior:**
  - `WorkerLock` provides single-worker process locking using OS-level file locking.
  - Windows (`os.name == "nt"`): uses `msvcrt.locking(fileno, msvcrt.LK_NBLCK, 1)` on a 1-byte region of `deal_hunter_worker.lock` (`runtime_lock.py:45`).
  - POSIX (`os.name != "nt"`): uses `fcntl.flock(fileno, fcntl.LOCK_EX | fcntl.LOCK_NB)` (`runtime_lock.py:54`).
  - On conflict, catches `(BlockingIOError, OSError)` and raises `WorkerAlreadyRunningError(f"Worker lock {self.lock_path} is held by another process.")` (`runtime_lock.py:49-51`, `58-60`).
  - On acquisition, writes `f"pid={os.getpid()}\n"` for diagnostics (`runtime_lock.py:65`).
  - On release, unlocks byte/file via `msvcrt.LK_UNLCK` or `fcntl.LOCK_UN`, closes `_file`, and resets `_file = None`, `_acquired = False` (`runtime_lock.py:80-103`).
  - Implements `__enter__` and `__exit__` context manager (`runtime_lock.py:104-109`).
- **Call Sites:**
  - `main.py:675-681`: `worker_lock = WorkerLock(); worker_lock.acquire()` at startup; `worker_lock.release()` in `finally:` block (`main.py:748`).
  - `credential_recovery.py:151`, `scripts/restore_state.py:61`, `scripts/rotate_master_key.py:83`, `tests/test_backup_restore.py:150`, `tests/test_storage_migrations.py:114`.
- **Target PostgreSQL Advisory Lock:**
  - Key: `0x4445414C` (ASCII for `'DEAL'`, decimal `1145389388`).
  - Acquisition function: `SELECT pg_try_advisory_lock(%s)` with `(0x4445414C,)`.
  - Release function: `SELECT pg_advisory_unlock(%s)` with `(0x4445414C,)`.
  - Session-level constraint: In PostgreSQL, `pg_try_advisory_lock` binds to the active database connection/session. If the connection closes, the advisory lock is released automatically by PostgreSQL.

---

### 1.2 Secret Storage (`secret_store.py`)
- **File & Lines:** `secret_store.py:1-179`
- **Encryption Scheme:**
  - Key derivation: `_raw_encryption_key()` reads `ENCRYPTION_KEY` from `runtime_env.master_secret("ENCRYPTION_KEY")` and validates via `credential_recovery.valid_key(value)`.
  - Cipher initialization:
    ```python
    digest = hashlib.sha256(_raw_encryption_key().encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))
    ```
    (`secret_store.py:53-55`). SHA-256 yields a 32-byte digest, which URL-safe base64 encodes to 44 characters as required by `Fernet`.
  - Fernet specification: 128-bit AES in CBC mode with PKCS7 padding and HMAC-SHA256 authenticated encryption using a 256-bit derived key.
  - Ciphertext Format:
    - Current: `ENCRYPTED_PREFIX = "enc:v1:"` (`secret_store.py:11`). Encrypted values return `"enc:v1:" + token` (`secret_store.py:68`).
    - Legacy fallback: tokens starting with `"gAAAA"` decrypted with `_legacy_cipher()` (`secret_store.py:58-60`, `80-81`).
  - Decryption error: Raises `SecretConfigurationError` on `(InvalidToken, ValueError, UnicodeError)` (`secret_store.py:82-85`).
- **Discrepancy / Gap Identified:**
  - The implementation plan Task 6 references `secret_store.encrypt_credential` and `secret_store.decrypt_credential`.
  - The existing functions in `secret_store.py` are named `encrypt_secret` (`secret_store.py:63`) and `decrypt_secret` (`secret_store.py:71`).
  - `SENSITIVE_SETTING_KEYS` is restricted to `frozenset({"API_ID", "API_HASH", "BOT_TOKEN", "EXTRAPE_AFFID", "EXTRAPE_PARAM1"})` (`secret_store.py:12-18`). Calling `set_secret` or `get_secret` with any other key raises `ValueError(f"Unsupported sensitive setting: {key}")` (`secret_store.py:91-92`, `102-103`).

---

### 1.3 Telethon Userbot Authentication & Session Persistence (`login_userbot.py`, `userbot/extrape_agent.py`)
- **File & Lines:**
  - `login_userbot.py:1-66`
  - `userbot/extrape_agent.py:1-234`
- **Current Authentication & Storage:**
  - Session resolution: `_resolve_session_file(config.SESSION_PATH)` returns path prefix `userbot/extrape_session/extrape` (`userbot/extrape_agent.py:41-57`).
  - Telethon appends `.session`, creating a local SQLite database file `userbot/extrape_session/extrape.session` on disk.
  - Interactive login (`login_userbot.py:38-66`):
    - `client = TelegramClient(session_file, API_ID, API_HASH)`
    - `await client.connect()`
    - If `not await client.is_user_authorized()`: executes `await client.start()`, interactively prompting operator for phone number, login code, and 2FA password.
    - Saves SQLite session file locally at `session_file.session`.
  - Worker conversion (`userbot/extrape_agent.py:178-208`):
    - Dedicated event loop thread (`_loop_thread`, `TelethonLoop`).
    - On every `_run_async(original_link)` call: acquires `_session_lock = threading.Lock()`.
    - Creates `client = TelegramClient(_session_file, api_id, api_hash)`.
    - Connects, sends link to `@ExtraPeBot`, awaits response, disconnects, and releases lock.
    - If `not await client.is_user_authorized()`, logs warning and returns original link without conversion.
- **Portability Limitation:**
  - Because auth is tied to `extrape.session` on local disk, moving to another laptop or server requires copying binary `.session` files or repeating interactive phone OTP login.
- **StringSession Integration Points:**
  - Telethon supports `from telethon.sessions import StringSession`.
  - `client.session.save()` exports the session as a portable base64 string.
  - `TelegramClient(StringSession(token), api_id, api_hash)` initializes an authorized client purely from memory.
  - Saving StringSession:
    - After `client.start()` or `client.is_user_authorized()` in `login_userbot.py`, call `client.session.save()`.
    - Encrypt via Fernet AES-256 and store in `settings` table with key `'telethon_string_session'`.
  - Loading StringSession:
    - In `userbot/extrape_agent.py`: `load_string_session()` retrieves `'telethon_string_session'` from `db_manager.get_setting()`, decrypts it, and returns the token.
  - Fallback Behavior:
    - If `'telethon_string_session'` is unset or None, fall back to file-based session `_session_file`.
    - If decryption fails (e.g., `SecretConfigurationError`, corrupted token, or wrong `ENCRYPTION_KEY`), catch the exception, log a descriptive warning (`logger.warning("[ExtraPe] Failed to decrypt telethon_string_session (%s); falling back to file session.")`), and fall back to file session `_session_file`.

---

### 1.4 Test Suite Survey (`tests/`)
- **Pytest Command & Output:**
  - Running `.\.venv\Scripts\python.exe -m pytest -q` executed all tests:
    - Result: `393 passed in 44.73s`.
    - Exit code: `0`.
- **Database Mocking & Isolation Patterns:**
  - `tests/conftest.py:20-37`:
    - Creates a session-scoped temporary directory: `_test_path = Path(tempfile.mkdtemp(prefix="deal_hunter_test_"))`.
    - Configures environment: `os.environ["ENCRYPTION_KEY"] = "t" * 64`, `os.environ["FLASK_SECRET_KEY"] = "f" * 64`, `os.environ["DEAL_HUNTER_ENV_FILE"] = str(_test_path / ".env")`, `os.environ["DEAL_HUNTER_DATA_DIR"] = str(_test_path / "data")`.
    - Overrides `db_manager.DB_PATH = str(_test_path / "test_bot_data.db")` and calls `db_manager.init_db()`.
  - Per-test fixtures:
    - `temp_db` in `tests/test_db_manager.py:8-16`: overrides `db_manager.DB_PATH` to `tmp_path / "test.db"` and calls `db_manager.init_db()`, resetting on teardown.
    - `secret_db` in `tests/conftest.py:61-71`: monkeypatches `db_manager.DB_PATH`, sets synthetic 64-char key, calls `init_db()`, and runs `database.migrations.run_migrations()`.
  - Unit Mocking Patterns:
    - Heavy use of `pytest` `monkeypatch` (`monkeypatch.setattr`, `monkeypatch.setenv`, `monkeypatch.delenv`).
    - Offline mock clients: `ReplyClient` in `tests/test_extrape_agent.py:65-94` mocks `TelegramClient` and `client.conversation('@ExtraPeBot')` to test timeouts, inline buttons, and invalid links without network I/O.
    - Unit testing of PostgreSQL mode: Can use `unittest.mock.MagicMock` to mock `psycopg` connection and cursor objects as demonstrated in Task 2 & Task 5 in the implementation plan.

---

## 2. Logic Chain

1. **Dual-Mode Worker Locking:**
   - *Premise:* When `SUPABASE_DB_URL` is set, multiple laptops could connect to the same remote Supabase database. Local file locks on Laptop A do not prevent Laptop B from running `main.py`.
   - *Observation:* `runtime_lock.py` currently locks only a local filesystem file (`deal_hunter_worker.lock`).
   - *Deduction:* `WorkerLock.acquire()` must check `is_postgres()` from `database.engine`. If True, it must call `SELECT pg_try_advisory_lock(%s)` with parameter `(0x4445414C,)` against PostgreSQL. If False, another instance is already running; raising `WorkerAlreadyRunningError` halts execution before any worker loops begin.
   - *Critical Constraint:* PostgreSQL session advisory locks are tied to the connection. `WorkerLock` must maintain a dedicated open connection in `self._pg_conn` until `WorkerLock.release()` calls `SELECT pg_advisory_unlock(%s)` and closes the connection.
   - *SQLite Preservation:* If `is_postgres()` is False (local SQLite), `WorkerLock` bypasses PostgreSQL and executes the existing file lock logic, preserving 100% backward compatibility for all existing local workflows and tests.

2. **Credential Consistency & Telethon StringSession Sync:**
   - *Premise:* A remote database stores shared application state across machines, but secrets must never be visible to database administrators or exposed in plaintext.
   - *Observation:* `secret_store.py` encrypts values using Fernet with a SHA-256 derived key from `ENCRYPTION_KEY`, prepending `"enc:v1:"`.
   - *Observation:* The implementation plan specifies `encrypt_credential` and `decrypt_credential` in `secret_store.py`, while existing code defines `encrypt_secret` and `decrypt_secret`. Furthermore, `SENSITIVE_SETTING_KEYS` restricts allowed keys in `set_secret` / `get_secret`.
   - *Deduction:* Exposing aliases `encrypt_credential = encrypt_secret` and `decrypt_credential = decrypt_secret` in `secret_store.py` reconciles the naming without breaking existing code.
   - *Deduction:* `save_string_session(session_string)` and `load_string_session()` should be placed in `userbot/extrape_agent.py` (and/or `secret_store.py`), using `encrypt_credential` to encrypt the session string and storing it under `'telethon_string_session'` in the `settings` table.
   - *Deduction:* If `load_string_session()` encounters a decryption error (e.g. wrong `ENCRYPTION_KEY` on a newly cloned laptop), it must catch `Exception`, log a diagnostic message, and return `None` to trigger file-based fallback rather than crashing.

3. **Zero-Regression Test Suite Architecture:**
   - *Premise:* All 393 existing tests must continue to pass without a live Supabase database.
   - *Observation:* `.\.venv\Scripts\python.exe -m pytest` passes all 393 tests in 44.73s.
   - *Observation:* Existing tests run in SQLite mode because neither `SUPABASE_DB_URL` nor `DATABASE_URL` is set in the test environment.
   - *Deduction:* By ensuring `is_postgres()` returns False when these environment variables are unset, all 393 existing tests will continue taking the SQLite path. New tests for PostgreSQL schema (`test_pg_schema.py`), query translation (`test_database_engine.py`), fast cache (`test_fast_cache.py`), advisory lock (`test_advisory_lock.py`), and string session sync (`test_string_session_sync.py`) can be fully tested using mocks and SQLite fallback.

---

## 3. Caveats

1. **Session Connection Lifetime for Advisory Lock:**
   If `WorkerLock` retrieves a connection from a shared connection pool, another thread or connection pool recycling must not close or reset that connection. A dedicated connection instance must be retained in `WorkerLock._pg_conn` for the duration of the lock.
2. **Key Consistency Across Laptops:**
   If Laptop B connects to the same Supabase instance as Laptop A but uses a different `ENCRYPTION_KEY`, decrypting `telethon_string_session` and API keys will fail with `InvalidToken`. The error handling must clearly direct the user to verify `ENCRYPTION_KEY` or re-authenticate.
3. **Telethon Version & Optional Dependency:**
   In environments where `telethon` is not installed or optional, `StringSession` import must be guarded with `try ... except ImportError` to match the existing pattern in `userbot/extrape_agent.py:25-28`.

---

## 4. Conclusion

1. **`runtime_lock.py` Integration:**
   - Add backend branch in `WorkerLock.acquire()`:
     - When `is_postgres()`: Acquire dedicated connection `self._pg_conn`, execute `SELECT pg_try_advisory_lock(%s)` with `(0x4445414C,)`. If result is `False`, raise `WorkerAlreadyRunningError("Another worker instance holds the database advisory lock")`.
     - When `not is_postgres()`: Execute existing `msvcrt`/`fcntl` file locking on `self.lock_path`.
   - In `WorkerLock.release()`: If `self._pg_conn`, execute `SELECT pg_advisory_unlock(%s)`, close `self._pg_conn`, and set to `None`. If `self._file`, release file lock and close.
2. **`secret_store.py` Enhancement:**
   - Export `encrypt_credential = encrypt_secret` and `decrypt_credential = decrypt_secret` for full compatibility with Task 6 specifications.
   - Add `"telethon_string_session"` to `SENSITIVE_SETTING_KEYS` to permit secure setting retrieval through `secret_store` if invoked via `get_secret` / `set_secret`.
3. **`login_userbot.py` & `userbot/extrape_agent.py` Session Portability:**
   - In `userbot/extrape_agent.py`: Implement `save_string_session(session_string: str)` and `load_string_session() -> str | None`.
   - In `login_userbot.py`: After successful interactive login, call `save_string_session(client.session.save())`.
   - In `userbot/extrape_agent.py:_run_async`: If `load_string_session()` returns a token, connect using `TelegramClient(StringSession(token), api_id, api_hash)`. If `None` or decryption fails, fallback to `TelegramClient(_session_file, api_id, api_hash)`.
4. **Testing Landscape:**
   - Existing 393 tests are executed via `.\.venv\Scripts\python.exe -m pytest` and pass 100%.
   - Tests rely on SQLite isolation via `tmp_path` and `monkeypatch`.
   - All new PostgreSQL functionality can be thoroughly validated using unit tests with mocks (`MagicMock`) and schema file parsing, ensuring no live cloud resources are required for local test execution.

---

## 5. Verification Method

To independently verify the findings in this report:

1. **Run Full Test Suite:**
   ```powershell
   .\.venv\Scripts\python.exe -m pytest -q
   ```
   *Expected:* `393 passed in ~45s` with exit code 0.

2. **Verify File Locking in `runtime_lock.py`:**
   ```powershell
   .\.venv\Scripts\python.exe -m pytest tests/test_storage_migrations.py -k "test_worker_lock" -v
   ```
   *Expected:* 2 tests pass (`test_worker_lock_exclusive_ownership`, `test_worker_lock_context_manager`).

3. **Verify Secret Storage Functions:**
   ```powershell
   .\.venv\Scripts\python.exe -m pytest tests/test_secret_store.py -v
   ```
   *Expected:* 3 tests pass. Inspect `secret_store.py` lines 63 and 71 to confirm function names `encrypt_secret` and `decrypt_secret`.

4. **Verify ExtraPe Agent Testing Pattern:**
   ```powershell
   .\.venv\Scripts\python.exe -m pytest tests/test_extrape_agent.py -v
   ```
   *Expected:* All tests pass. Inspect `tests/test_extrape_agent.py:65-94` to verify `ReplyClient` offline mock pattern.
