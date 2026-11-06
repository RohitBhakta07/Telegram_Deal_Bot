"""Adversarial stress harness for generator exception propagation and lifecycle.

Tests get_db_cursor() and get_db_connection() under hostile conditions:
- OperationalError (database locked, no such table, admin termination)
- ValueError (business logic failure)
- Broken rollback/close handles (simulating dead connections)
- Direct generator throw() vs context manager exit
- Verification of exact exception identity, rollback execution, and cursor cleanup.
"""

import os
import sys
import sqlite3
from unittest.mock import MagicMock, patch
import pytest
import psycopg

from database.engine import (
    get_db_cursor,
    get_db_connection,
    reset_pool,
)


EXCEPTIONS_TO_TEST = [
    sqlite3.OperationalError("database is locked"),
    sqlite3.OperationalError("no such table: xyz"),
    psycopg.OperationalError("terminating connection due to administrator command"),
    ValueError("custom business logic failure"),
]


class ConnectionProxy:
    """Proxy wrapping a real connection to spy on method calls like rollback/close."""

    def __init__(self, real_conn):
        self._real_conn = real_conn
        self.rollback_called = False
        self.commit_called = False
        self.cursor_instances = []

    def rollback(self):
        self.rollback_called = True
        return self._real_conn.rollback()

    def commit(self):
        self.commit_called = True
        return self._real_conn.commit()

    def cursor(self, *args, **kwargs):
        real_cur = self._real_conn.cursor(*args, **kwargs)
        cur_proxy = CursorProxy(real_cur)
        self.cursor_instances.append(cur_proxy)
        return cur_proxy

    def __getattr__(self, name):
        return getattr(self._real_conn, name)


class CursorProxy:
    """Proxy wrapping a real cursor to spy on close calls."""

    def __init__(self, real_cur):
        self._real_cur = real_cur
        self.close_called = False

    def close(self):
        self.close_called = True
        return self._real_cur.close()

    def __getattr__(self, name):
        return getattr(self._real_cur, name)


class TestSQLiteGeneratorLifecycle:
    """Adversarial tests for SQLite generator lifecycle and exception propagation."""

    @pytest.mark.parametrize("exc", EXCEPTIONS_TO_TEST, ids=lambda e: f"{type(e).__name__}:{e}")
    def test_cursor_context_manager_exception_propagation_and_cleanup(self, exc, monkeypatch, tmp_path):
        monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reset_pool()

        test_db = str(tmp_path / "test_cursor_cm.db")
        # Initialize table
        with get_db_cursor(db_path=test_db) as cur:
            cur.execute("CREATE TABLE test_items (id INTEGER PRIMARY KEY, val TEXT)")
        reset_pool()

        real_get_sqlite = __import__("database.engine", fromlist=["_get_sqlite_connection"])._get_sqlite_connection
        conn_proxy = None

        def hooked_get_sqlite(*args, **kwargs):
            nonlocal conn_proxy
            conn = real_get_sqlite(*args, **kwargs)
            conn_proxy = ConnectionProxy(conn)
            return conn_proxy

        with patch("database.engine._get_sqlite_connection", side_effect=hooked_get_sqlite):
            with pytest.raises(type(exc)) as exc_info:
                with get_db_cursor(db_path=test_db) as cur:
                    cur.execute("INSERT INTO test_items (val) VALUES ('uncommitted')")
                    raise exc

        # Assertions
        assert exc_info.value is exc, f"Expected exact exception instance {exc}, got {exc_info.value}"
        assert conn_proxy is not None
        assert conn_proxy.rollback_called is True, f"Rollback was not executed for {exc}"
        assert len(conn_proxy.cursor_instances) > 0
        assert conn_proxy.cursor_instances[0].close_called is True, f"Cursor was not closed for {exc}"

        # Empirically verify database transaction rolled back (table is empty)
        reset_pool()
        with get_db_cursor(db_path=test_db) as cur:
            cur.execute("SELECT COUNT(*) FROM test_items")
            count = cur.fetchone()[0]
            assert count == 0, f"Transaction was not rolled back in DB, found {count} rows"

    @pytest.mark.parametrize("exc", EXCEPTIONS_TO_TEST, ids=lambda e: f"{type(e).__name__}:{e}")
    def test_cursor_direct_generator_throw(self, exc, monkeypatch, tmp_path):
        monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reset_pool()

        test_db = str(tmp_path / "test_cursor_throw.db")
        with get_db_cursor(db_path=test_db) as cur:
            cur.execute("CREATE TABLE test_items (id INTEGER PRIMARY KEY, val TEXT)")
        reset_pool()

        real_get_sqlite = __import__("database.engine", fromlist=["_get_sqlite_connection"])._get_sqlite_connection
        conn_proxy = None

        def hooked_get_sqlite(*args, **kwargs):
            nonlocal conn_proxy
            conn = real_get_sqlite(*args, **kwargs)
            conn_proxy = ConnectionProxy(conn)
            return conn_proxy

        with patch("database.engine._get_sqlite_connection", side_effect=hooked_get_sqlite):
            cm = get_db_cursor(db_path=test_db)
            gen = cm.gen
            cur = next(gen)
            cur.execute("INSERT INTO test_items (val) VALUES ('uncommitted')")

            caught = None
            try:
                gen.throw(exc)
            except BaseException as e:
                caught = e

        assert caught is exc, f"Expected exact exception instance {exc}, got {caught}"
        assert not isinstance(caught, RuntimeError), f"RuntimeError raised instead of {exc}"
        assert conn_proxy is not None
        assert conn_proxy.rollback_called is True
        assert conn_proxy.cursor_instances[0].close_called is True

        # Empirically verify DB rollback
        reset_pool()
        with get_db_cursor(db_path=test_db) as cur:
            cur.execute("SELECT COUNT(*) FROM test_items")
            assert cur.fetchone()[0] == 0

    @pytest.mark.parametrize("exc", EXCEPTIONS_TO_TEST, ids=lambda e: f"{type(e).__name__}:{e}")
    def test_connection_context_manager_exception_propagation(self, exc, monkeypatch):
        monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reset_pool()

        with pytest.raises(type(exc)) as exc_info:
            with get_db_connection(db_path=":memory:") as conn:
                raise exc

        assert exc_info.value is exc

    @pytest.mark.parametrize("exc", EXCEPTIONS_TO_TEST, ids=lambda e: f"{type(e).__name__}:{e}")
    def test_connection_direct_generator_throw(self, exc, monkeypatch):
        monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reset_pool()

        cm = get_db_connection(db_path=":memory:")
        gen = cm.gen
        conn = next(gen)

        caught = None
        try:
            gen.throw(exc)
        except BaseException as e:
            caught = e

        assert caught is exc
        assert not isinstance(caught, RuntimeError)

    def test_cursor_failing_rollback_and_close_still_propagates_original_exception(self, monkeypatch):
        monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reset_pool()

        original_exc = sqlite3.OperationalError("database is locked")

        # Mock connection where rollback and close fail catastrophically
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value = mock_cur
        mock_conn.rollback.side_effect = sqlite3.OperationalError("cannot rollback - disk error")
        mock_cur.close.side_effect = sqlite3.OperationalError("cannot close - resource dead")

        with patch("database.engine._get_sqlite_connection", return_value=mock_conn):
            with pytest.raises(sqlite3.OperationalError) as exc_info:
                with get_db_cursor(db_path=":memory:") as cur:
                    raise original_exc

        assert exc_info.value is original_exc
        mock_conn.rollback.assert_called_once()
        mock_cur.close.assert_called_once()


class TestPostgresGeneratorLifecycle:
    """Adversarial tests for PostgreSQL generator lifecycle and exception propagation."""

    @pytest.mark.parametrize("exc", EXCEPTIONS_TO_TEST, ids=lambda e: f"{type(e).__name__}:{e}")
    def test_postgres_cursor_exception_propagation_and_cleanup(self, exc, monkeypatch):
        monkeypatch.setenv(
            "SUPABASE_DB_URL",
            "postgresql://postgres:secret@db.supabase.co:5432/postgres?sslmode=require",
        )
        reset_pool()

        mock_pool = MagicMock()
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value = mock_cur
        mock_conn_ctx = MagicMock()
        mock_conn_ctx.__enter__.return_value = mock_conn
        mock_pool.connection.return_value = mock_conn_ctx

        with patch("psycopg_pool.ConnectionPool", return_value=mock_pool):
            with pytest.raises(type(exc)) as exc_info:
                with get_db_cursor() as cur:
                    raise exc

            assert exc_info.value is exc
            mock_conn.rollback.assert_called_once()
            mock_cur.close.assert_called_once()
            mock_conn_ctx.__exit__.assert_called_once()

        reset_pool()

    @pytest.mark.parametrize("exc", EXCEPTIONS_TO_TEST, ids=lambda e: f"{type(e).__name__}:{e}")
    def test_postgres_cursor_direct_generator_throw(self, exc, monkeypatch):
        monkeypatch.setenv(
            "SUPABASE_DB_URL",
            "postgresql://postgres:secret@db.supabase.co:5432/postgres?sslmode=require",
        )
        reset_pool()

        mock_pool = MagicMock()
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value = mock_cur
        mock_conn_ctx = MagicMock()
        mock_conn_ctx.__enter__.return_value = mock_conn
        mock_pool.connection.return_value = mock_conn_ctx

        with patch("psycopg_pool.ConnectionPool", return_value=mock_pool):
            cm = get_db_cursor()
            gen = cm.gen
            cur = next(gen)

            caught = None
            try:
                gen.throw(exc)
            except BaseException as e:
                caught = e

            assert caught is exc
            assert not isinstance(caught, RuntimeError)
            mock_conn.rollback.assert_called_once()
            mock_cur.close.assert_called_once()
            mock_conn_ctx.__exit__.assert_called_once()

        reset_pool()

    @pytest.mark.parametrize("exc", EXCEPTIONS_TO_TEST, ids=lambda e: f"{type(e).__name__}:{e}")
    def test_postgres_connection_exception_propagation(self, exc, monkeypatch):
        monkeypatch.setenv(
            "SUPABASE_DB_URL",
            "postgresql://postgres:secret@db.supabase.co:5432/postgres?sslmode=require",
        )
        reset_pool()

        mock_pool = MagicMock()
        mock_conn = MagicMock()
        mock_conn_ctx = MagicMock()
        mock_conn_ctx.__enter__.return_value = mock_conn
        mock_pool.connection.return_value = mock_conn_ctx

        with patch("psycopg_pool.ConnectionPool", return_value=mock_pool):
            with pytest.raises(type(exc)) as exc_info:
                with get_db_connection() as conn:
                    raise exc

            assert exc_info.value is exc
            mock_conn_ctx.__exit__.assert_called_once()
            args, _ = mock_conn_ctx.__exit__.call_args
            assert args[0] is type(exc)
            assert args[1] is exc

        reset_pool()

    @pytest.mark.parametrize("exc", EXCEPTIONS_TO_TEST, ids=lambda e: f"{type(e).__name__}:{e}")
    def test_postgres_connection_direct_generator_throw(self, exc, monkeypatch):
        monkeypatch.setenv(
            "SUPABASE_DB_URL",
            "postgresql://postgres:secret@db.supabase.co:5432/postgres?sslmode=require",
        )
        reset_pool()

        mock_pool = MagicMock()
        mock_conn = MagicMock()
        mock_conn_ctx = MagicMock()
        mock_conn_ctx.__enter__.return_value = mock_conn
        mock_pool.connection.return_value = mock_conn_ctx

        with patch("psycopg_pool.ConnectionPool", return_value=mock_pool):
            cm = get_db_connection()
            gen = cm.gen
            conn = next(gen)

            caught = None
            try:
                gen.throw(exc)
            except BaseException as e:
                caught = e

            assert caught is exc
            assert not isinstance(caught, RuntimeError)
            mock_conn_ctx.__exit__.assert_called_once()

        reset_pool()

    def test_postgres_cursor_broken_rollback_and_close_propagates_original(self, monkeypatch):
        monkeypatch.setenv(
            "SUPABASE_DB_URL",
            "postgresql://postgres:secret@db.supabase.co:5432/postgres?sslmode=require",
        )
        reset_pool()

        original_exc = psycopg.OperationalError("terminating connection due to administrator command")

        mock_pool = MagicMock()
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value = mock_cur
        mock_conn.rollback.side_effect = psycopg.OperationalError("connection closed during rollback")
        mock_cur.close.side_effect = psycopg.OperationalError("connection closed during close")
        mock_conn_ctx = MagicMock()
        mock_conn_ctx.__enter__.return_value = mock_conn
        mock_pool.connection.return_value = mock_conn_ctx

        with patch("psycopg_pool.ConnectionPool", return_value=mock_pool):
            with pytest.raises(psycopg.OperationalError) as exc_info:
                with get_db_cursor() as cur:
                    raise original_exc

            assert exc_info.value is original_exc
            mock_conn.rollback.assert_called_once()
            mock_cur.close.assert_called_once()
            mock_conn_ctx.__exit__.assert_called_once()

        reset_pool()
