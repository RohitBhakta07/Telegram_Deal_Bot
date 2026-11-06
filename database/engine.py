"""Dual-engine database adapter and query translation layer.

Supports Supabase PostgreSQL (via psycopg and psycopg_pool) and local SQLite fallback.
Provides backend detection, SSL enforcement, query syntax translation, connection
pooling, retry logic, and cursor lifecycle management.
"""

import os
import re
import sys
import time
import sqlite3
import threading
from contextlib import contextmanager
from typing import Optional, Any, Generator

try:
    import psycopg
except ImportError:
    psycopg = None

try:
    import psycopg_pool
except ImportError:
    psycopg_pool = None

# Default advisory lock ID ('DEAL' in hex) for distributed process exclusivity
ADVISORY_LOCK_ID = 0x4445414C

# Module-level connection pool singleton and lock for PostgreSQL
_pg_pool: Optional[Any] = None
_pool_lock = threading.Lock()

# Thread-local storage for SQLite connection reuse
_sqlite_cache = threading.local()


def is_postgres() -> bool:
    """Return True if PostgreSQL environment variable is configured and non-empty."""
    return get_postgres_url() is not None


def get_postgres_url() -> Optional[str]:
    """Return sanitized, SSL-enforced PostgreSQL connection URL if configured."""
    for key in ("SUPABASE_DB_URL", "DATABASE_URL"):
        val = os.environ.get(key)
        if val and val.strip():
            return enforce_ssl(val.strip())
    return None


def enforce_ssl(dsn: str) -> str:
    """Ensure PostgreSQL connection string enforces sslmode=require."""
    if not dsn:
        return dsn
    if "sslmode=" not in dsn:
        sep = "&" if "?" in dsn else "?"
        return f"{dsn}{sep}sslmode=require"
    return re.sub(r"sslmode=[^&]+", "sslmode=require", dsn)


def translate_query(sql: str, backend: str = "postgres") -> str:
    """Translate SQL query syntax between SQLite and PostgreSQL.

    In PostgreSQL mode:
    - Normalizes dialects: DATE('now') -> CURRENT_DATE, BEGIN IMMEDIATE -> BEGIN.
    - Preserves string literals (single/double quotes) including question marks and escaped quotes.
    - Translates '?' parameter placeholders to '%s'.
    - Escapes literal '%' as '%%' (or preserves already-escaped '%%') for psycopg formatting.
    """
    if backend != "postgres":
        return sql

    # Dialect normalizations
    # 1. DATE('now') / date('now') -> CURRENT_DATE
    sql = re.sub(r"(?i)\bdate\s*\(\s*['\"]now['\"]\s*\)", "CURRENT_DATE", sql)
    # 2. BEGIN IMMEDIATE -> BEGIN
    sql = re.sub(r"(?i)\bBEGIN\s+IMMEDIATE\b", "BEGIN", sql)

    # Token-based placeholder & percent-sign handling
    tokens = []
    i = 0
    n = len(sql)
    in_quote = False
    quote_char = ""

    while i < n:
        ch = sql[i]
        if ch in ("'", '"'):
            if not in_quote:
                in_quote = True
                quote_char = ch
                tokens.append(ch)
                i += 1
            elif quote_char == ch:
                # Check for SQL escaped quotes ('')
                if i + 1 < n and sql[i + 1] == quote_char:
                    tokens.append(quote_char)
                    tokens.append(quote_char)
                    i += 2
                else:
                    in_quote = False
                    tokens.append(ch)
                    i += 1
            else:
                tokens.append(ch)
                i += 1
        elif in_quote:
            if ch == "\\":
                tokens.append(ch)
                if i + 1 < n:
                    tokens.append(sql[i + 1])
                    i += 2
                else:
                    i += 1
            elif ch == "%":
                if i + 1 < n and sql[i + 1] == "%":
                    tokens.append("%%")
                    i += 2
                else:
                    tokens.append("%%")
                    i += 1
            else:
                tokens.append(ch)
                i += 1
        else:
            if ch == "?":
                tokens.append("%s")
                i += 1
            elif ch == "%":
                if i + 1 < n and sql[i + 1] == "%":
                    tokens.append("%%")
                    i += 2
                else:
                    tokens.append("%%")
                    i += 1
            else:
                tokens.append(ch)
                i += 1

    return "".join(tokens)


def get_sqlite_path(db_path: Optional[str] = None) -> str:
    """Resolve SQLite database path."""
    if db_path:
        return str(db_path)
    try:
        from runtime_env import database_path
        return str(database_path())
    except Exception:
        return "dealbot.db"


def _enable_sqlite_pragmas(conn: sqlite3.Connection) -> None:
    """Enable durability, performance, and integrity pragmas for SQLite."""
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA secure_delete=ON")
    except Exception:
        pass


def _get_sqlite_connection(
    db_path: Optional[str] = None,
    retries: int = 3,
    retry_delay: float = 0.5,
) -> sqlite3.Connection:
    """SQLite connection with retry logic and per-thread caching."""
    target_path = get_sqlite_path(db_path)
    if hasattr(_sqlite_cache, "conn") and getattr(_sqlite_cache, "db_path", None) == target_path:
        try:
            _sqlite_cache.conn.execute("SELECT 1")
            return _sqlite_cache.conn
        except (sqlite3.ProgrammingError, sqlite3.OperationalError):
            pass

    for attempt in range(retries):
        try:
            conn = sqlite3.connect(target_path, timeout=15)
            _enable_sqlite_pragmas(conn)
            _sqlite_cache.conn = conn
            _sqlite_cache.db_path = target_path
            return conn
        except sqlite3.OperationalError as e:
            if attempt < retries - 1:
                time.sleep(retry_delay)
            else:
                raise e


def get_pool(dsn: Optional[str] = None) -> Any:
    """Retrieve or initialize the PostgreSQL connection pool."""
    global _pg_pool
    if _pg_pool is None:
        with _pool_lock:
            if _pg_pool is None:
                if psycopg_pool is None:
                    raise ImportError("psycopg_pool is required for PostgreSQL connection pooling")
                target_dsn = dsn or get_postgres_url()
                if not target_dsn:
                    raise ValueError("No PostgreSQL URL configured (SUPABASE_DB_URL or DATABASE_URL)")
                target_dsn = enforce_ssl(target_dsn)
                check_fn = getattr(psycopg_pool.ConnectionPool, "check_connection", None)
                _pg_pool = psycopg_pool.ConnectionPool(
                    conninfo=target_dsn,
                    min_size=1,
                    max_size=20,
                    timeout=15.0,
                    check=check_fn,
                    open=True,
                )
    return _pg_pool


def reset_pool() -> None:
    """Close and reset connection pool and thread-local SQLite cache (useful for test isolation)."""
    global _pg_pool
    with _pool_lock:
        if _pg_pool is not None:
            try:
                _pg_pool.close()
            except Exception:
                pass
            _pg_pool = None

    if hasattr(_sqlite_cache, "conn"):
        try:
            _sqlite_cache.conn.close()
        except Exception:
            pass
        delattr(_sqlite_cache, "conn")
    if hasattr(_sqlite_cache, "db_path"):
        delattr(_sqlite_cache, "db_path")


def connect_postgres(dsn: Optional[str] = None, *args: Any, **kwargs: Any) -> Any:
    """Create a direct, dedicated PostgreSQL connection (e.g. for advisory locks)."""
    if psycopg is None:
        raise ImportError("psycopg is required for PostgreSQL connections")
    target_dsn = dsn or get_postgres_url()
    if not target_dsn:
        raise ValueError("No PostgreSQL connection URL configured")
    return psycopg.connect(enforce_ssl(target_dsn), *args, **kwargs)


def _get_transient_exceptions():
    """Tuple of transient disconnect/network exception types."""
    exc_list = [sqlite3.OperationalError, ConnectionResetError, OSError]
    if psycopg is not None:
        exc_list.append(psycopg.OperationalError)
    return tuple(exc_list)


@contextmanager
def get_db_connection(
    dsn: Optional[str] = None,
    db_path: Optional[str] = None,
    retries: int = 3,
    retry_delay: float = 0.5,
) -> Generator[Any, None, None]:
    """Context manager yielding a pooled Postgres or thread-local SQLite connection.

    Retries automatically on transient connection acquisition failures.
    """
    if is_postgres():
        pool = get_pool(dsn)
        last_exc = None
        transient_exceptions = _get_transient_exceptions()
        conn_ctx = None
        conn = None
        for attempt in range(max(1, retries)):
            try:
                conn_ctx = pool.connection()
                conn = conn_ctx.__enter__()
                break
            except transient_exceptions as exc:
                last_exc = exc
                if attempt < max(1, retries) - 1:
                    time.sleep(retry_delay)
                else:
                    raise last_exc

        try:
            yield conn
        finally:
            if conn_ctx is not None:
                conn_ctx.__exit__(*sys.exc_info())
    else:
        conn = _get_sqlite_connection(db_path=db_path, retries=retries, retry_delay=retry_delay)
        yield conn


@contextmanager
def get_db_cursor(
    dsn: Optional[str] = None,
    db_path: Optional[str] = None,
    retries: int = 3,
    retry_delay: float = 0.5,
) -> Generator[Any, None, None]:
    """Context manager yielding a database cursor with automatic commit and rollback.

    Commits on normal exit, rolls back on exceptions, and closes the cursor.
    """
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
            try:
                cur.close()
            except Exception:
                pass
