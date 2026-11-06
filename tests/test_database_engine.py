"""Unit tests for database engine and query translation layer (database/engine.py)."""

import os
import sqlite3
from unittest.mock import MagicMock, patch
import pytest

from database.engine import (
    is_postgres,
    get_postgres_url,
    enforce_ssl,
    translate_query,
    get_db_connection,
    get_db_cursor,
    connect_postgres,
    reset_pool,
    _sqlite_cache,
)


class TestBackendSelection:
    """Tests for backend detection via environment variables."""

    def test_is_postgres_unset(self, monkeypatch):
        monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        assert is_postgres() is False

    def test_is_postgres_empty_or_whitespace(self, monkeypatch):
        monkeypatch.setenv("SUPABASE_DB_URL", "")
        monkeypatch.setenv("DATABASE_URL", "   ")
        assert is_postgres() is False

    def test_whitespace_supabase_url_does_not_shadow_database_url(self, monkeypatch):
        monkeypatch.setenv("SUPABASE_DB_URL", "   ")
        monkeypatch.setenv(
            "DATABASE_URL",
            "postgresql://postgres:secret@localhost:5432/mydb",
        )
        assert is_postgres() is True
        assert (
            get_postgres_url()
            == "postgresql://postgres:secret@localhost:5432/mydb?sslmode=require"
        )

    def test_is_postgres_supabase_url_set(self, monkeypatch):
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv(
            "SUPABASE_DB_URL",
            "postgresql://postgres:secret@db.supabase.co:5432/postgres",
        )
        assert is_postgres() is True

    def test_is_postgres_database_url_set(self, monkeypatch):
        monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
        monkeypatch.setenv(
            "DATABASE_URL",
            "postgresql://postgres:secret@localhost:5432/mydb",
        )
        assert is_postgres() is True


class TestSSLEnforcement:
    """Tests for enforce_ssl helper."""

    def test_enforce_ssl_appends_to_bare_url(self):
        url = "postgresql://user:pass@host:5432/db"
        assert enforce_ssl(url) == "postgresql://user:pass@host:5432/db?sslmode=require"

    def test_enforce_ssl_appends_to_url_with_query_params(self):
        url = "postgresql://user:pass@host:5432/db?connect_timeout=10"
        assert (
            enforce_ssl(url)
            == "postgresql://user:pass@host:5432/db?connect_timeout=10&sslmode=require"
        )

    def test_enforce_ssl_replaces_existing_non_require(self):
        url = "postgresql://user:pass@host:5432/db?sslmode=disable&connect_timeout=10"
        assert (
            enforce_ssl(url)
            == "postgresql://user:pass@host:5432/db?sslmode=require&connect_timeout=10"
        )

    def test_enforce_ssl_leaves_existing_require_unchanged(self):
        url = "postgresql://user:pass@host:5432/db?sslmode=require"
        assert enforce_ssl(url) == url


class TestQueryTranslation:
    """Tests for translate_query placeholder mapping, literal escaping, and dialect conversion."""

    def test_translate_query_sqlite_backend_unchanged(self):
        sql = "SELECT * FROM categories WHERE id = ? AND name = ?"
        assert translate_query(sql, "sqlite") == sql

    def test_translate_query_placeholders_postgres(self):
        sql = "SELECT * FROM categories WHERE id = ? AND name = ?"
        translated = translate_query(sql, "postgres")
        assert translated == "SELECT * FROM categories WHERE id = %s AND name = %s"

    def test_translate_query_preserves_question_mark_inside_literals(self):
        sql = "SELECT * FROM questions WHERE title = 'What?' AND id = ?"
        translated = translate_query(sql, "postgres")
        assert translated == "SELECT * FROM questions WHERE title = 'What?' AND id = %s"

    def test_translate_query_preserves_already_escaped_percent(self):
        sql = "SELECT * FROM deals WHERE title LIKE '%%deal%%' AND discount > ?"
        translated = translate_query(sql, "postgres")
        assert translated == "SELECT * FROM deals WHERE title LIKE '%%deal%%' AND discount > %s"

    def test_translate_query_escapes_single_percent_in_literals(self):
        sql = (
            "SELECT product_key FROM delivery_receipts WHERE channel_id = ? "
            "AND (product_key LIKE 'http://%' OR product_key LIKE 'https://%')"
        )
        translated = translate_query(sql, "postgres")
        assert "channel_id = %s" in translated
        assert "LIKE 'http://%%'" in translated
        assert "LIKE 'https://%%'" in translated

    def test_translate_query_dialect_date_now(self):
        sql = "SELECT COUNT(*) FROM sent_deals WHERE DATE(timestamp) = DATE('now')"
        translated = translate_query(sql, "postgres")
        assert "CURRENT_DATE" in translated
        assert "DATE('now')" not in translated

    def test_translate_query_dialect_begin_immediate(self):
        sql = "BEGIN IMMEDIATE"
        translated = translate_query(sql, "postgres")
        assert translated == "BEGIN"


class TestAdversarialQueryTranslation:
    """Adversarial stress tests for translate_query parameter translation and literal escaping."""

    def test_literal_question_marks_in_quotes(self):
        """Queries with multiple literal ? inside single and double quotes."""
        sql_in = """
        SELECT col1, "col?name?", 'What is your deal? Is it 50% off?' AS q
        FROM items
        WHERE status = ? AND description LIKE 'Why? Because!' AND code = ?
        """
        translated = translate_query(sql_in)
        assert '"col?name?"' in translated
        assert "'What is your deal? Is it 50%% off?'" in translated
        assert "'Why? Because!'" in translated
        assert "status = %s" in translated
        assert "code = %s" in translated
        assert translated.count("%s") == 2

    def test_escaped_quotes_and_empty_strings(self):
        """Queries with escaped quotes (\' and '') and empty strings."""
        sql_1 = "SELECT * FROM t WHERE name = 'It\\'s a ? question' AND val = ?"
        trans_1 = translate_query(sql_1)
        assert "\\'" in trans_1
        assert "It\\'s a ? question" in trans_1
        assert trans_1.count("%s") == 1

        sql_2 = "SELECT * FROM t WHERE name = 'It''s a ? question' AND val = ?"
        trans_2 = translate_query(sql_2)
        assert "''" in trans_2
        assert "It''s a ? question" in trans_2
        assert trans_2.count("%s") == 1

        sql_3 = 'SELECT "col\\"with?quote" FROM t WHERE id = ?'
        trans_3 = translate_query(sql_3)
        assert '"col\\"with?quote"' in trans_3
        assert trans_3.count("%s") == 1

        sql_4 = 'SELECT "col""with?quote" FROM t WHERE id = ?'
        trans_4 = translate_query(sql_4)
        assert '""' in trans_4
        assert trans_4.count("%s") == 1

        sql_5 = "SELECT * FROM t WHERE a = '' AND b = ? AND c = '''' AND d = ?"
        trans_5 = translate_query(sql_5)
        assert "a = ''" in trans_5
        assert "c = ''''" in trans_5
        assert trans_5.count("%s") == 2

    def test_nested_and_mixed_quotes(self):
        """Queries with single quotes inside double quotes and vice-versa."""
        sql_1 = 'SELECT "col\'name" FROM t WHERE val = \'He said "Hello?"\' AND id = ?'
        trans_1 = translate_query(sql_1)
        assert '"col\'name"' in trans_1
        assert '\'He said "Hello?"\'' in trans_1
        assert trans_1.count("%s") == 1

        sql_2 = "SELECT * FROM t WHERE desc = '50% off? \"Yes!\"' AND flag = ?"
        trans_2 = translate_query(sql_2)
        assert "'50%% off? \"Yes!\"'" in trans_2
        assert trans_2.count("%s") == 1

    def test_complex_like_clauses(self):
        """Queries with complex LIKE clauses: '%abc%', '%%def%%', '100% off'."""
        sql_1 = "SELECT * FROM deals WHERE title LIKE '%abc%' AND tag = ?"
        trans_1 = translate_query(sql_1)
        assert "LIKE '%%abc%%'" in trans_1
        assert trans_1.count("%s") == 1

        sql_2 = "SELECT * FROM deals WHERE title LIKE '%%def%%' AND tag = ?"
        trans_2 = translate_query(sql_2)
        assert "LIKE '%%def%%'" in trans_2
        assert trans_2.count("%s") == 1

        sql_3 = "SELECT * FROM deals WHERE title = '100% off' AND discount = ?"
        trans_3 = translate_query(sql_3)
        assert "'100%% off'" in trans_3
        assert trans_3.count("%s") == 1

        sql_4 = "SELECT * FROM deals WHERE text LIKE '%%%abc%%%def%%%' AND active = ?"
        trans_4 = translate_query(sql_4)
        assert "active = %s" in trans_4

    def test_mixed_parameters_and_literals(self):
        """Queries with both parameters and literals:
        SELECT * FROM deals WHERE title LIKE '%deal%' AND category = ? AND discount > ?
        """
        sql_in = "SELECT * FROM deals WHERE title LIKE '%deal%' AND category = ? AND discount > ?"
        translated = translate_query(sql_in)
        expected = "SELECT * FROM deals WHERE title LIKE '%%deal%%' AND category = %s AND discount > %s"
        assert translated == expected

    def test_batch_placeholders_and_multi_row_inserts(self):
        """Batch IN clauses and multi-row INSERT queries."""
        sql_in = "SELECT * FROM deals WHERE id IN (?, ?, ?, ?) AND category_id = ?"
        translated = translate_query(sql_in)
        assert translated == "SELECT * FROM deals WHERE id IN (%s, %s, %s, %s) AND category_id = %s"
        assert translated.count("%s") == 5

        sql_insert = "INSERT INTO deals (title, price, url) VALUES (?, ?, ?), (?, ?, ?)"
        trans_insert = translate_query(sql_insert)
        assert trans_insert == "INSERT INTO deals (title, price, url) VALUES (%s, %s, %s), (%s, %s, %s)"
        assert trans_insert.count("%s") == 6

    def test_dialect_variations(self):
        """Dialect conversions with spacing and casing variations."""
        variations = [
            ("SELECT date('now')", "SELECT CURRENT_DATE"),
            ("SELECT DATE('now')", "SELECT CURRENT_DATE"),
            ("SELECT  Date ( 'now' ) ", "SELECT  CURRENT_DATE "),
            ("SELECT date ( \"now\" )", "SELECT CURRENT_DATE"),
            ("BEGIN IMMEDIATE", "BEGIN"),
            ("begin   immediate", "begin"),
            ("BEGIN\nIMMEDIATE", "BEGIN"),
        ]
        for orig, exp in variations:
            trans = translate_query(orig)
            assert exp.lower() in trans.lower(), f"Failed for {orig} -> {trans}"

    def test_psycopg_query_parsing_and_parameter_mapping(self):
        """Verify that PostgreSQL psycopg parses and accepts the translated queries with parameters."""
        from psycopg._transformer import Transformer
        from psycopg._queries import PostgresQuery

        test_cases = [
            (
                "SELECT * FROM deals WHERE title LIKE '%deal%' AND category = ? AND discount > ?",
                ["Electronics", 20],
                2,
            ),
            (
                "SELECT * FROM deals WHERE title = '100% off' AND discount = ?",
                [100],
                1,
            ),
            (
                "SELECT 'What is your deal? 50% off' AS desc, name FROM items WHERE id = ? AND category = ?",
                [42, "books"],
                2,
            ),
            (
                "SELECT * FROM t WHERE name = 'It''s a ? question' AND val = ?",
                ["val1"],
                1,
            ),
            (
                "SELECT * FROM t WHERE name = 'It\\'s a ? question' AND val = ?",
                ["val2"],
                1,
            ),
            (
                "SELECT \"col?1\", 'literal?2' FROM t WHERE a = ? AND b = ? AND c = ?",
                [1, 2, 3],
                3,
            ),
            (
                "SELECT * FROM deals WHERE id IN (?, ?, ?) AND active = ?",
                [10, 20, 30, True],
                4,
            ),
            (
                "INSERT INTO deals (title, price) VALUES (?, ?), (?, ?)",
                ["Deal 1", 10.5, "Deal 2", 99.0],
                4,
            ),
            (
                "SELECT 10 % 3 AS modulo, * FROM deals WHERE title LIKE '%super%' AND id = ?",
                [5],
                1,
            ),
        ]

        for raw_sql, params, expected_param_count in test_cases:
            translated = translate_query(raw_sql, "postgres")
            transformer = Transformer()
            pq = PostgresQuery(transformer)
            pq.convert(translated, tuple(params))
            pq.dump(tuple(params))

            query_bytes = pq.query
            assert query_bytes is not None
            query_str = query_bytes.decode("utf-8")

            for idx in range(1, expected_param_count + 1):
                assert f"${idx}" in query_str, f"Expected ${idx} in {query_str}"

            assert len(pq._want_formats) == expected_param_count

            if "%deal%" in raw_sql:
                assert "%deal%" in query_str
            if "100% off" in raw_sql:
                assert "100% off" in query_str
            if "50% off" in raw_sql:
                assert "50% off" in query_str
            if "literal?2" in raw_sql:
                assert "literal?2" in query_str
            if "%super%" in raw_sql:
                assert "%super%" in query_str


class TestSQLiteLifecycle:
    """Tests for SQLite connection and cursor lifecycle."""

    def test_sqlite_connection_and_cursor_commit(self, tmp_path, monkeypatch):
        monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)

        test_db = str(tmp_path / "engine_test.db")
        with get_db_cursor(db_path=test_db) as cur:
            cur.execute("CREATE TABLE test_table (id INTEGER PRIMARY KEY, val TEXT)")
            cur.execute("INSERT INTO test_table (val) VALUES (?)", ("alpha",))

        # Check commit took effect
        with get_db_cursor(db_path=test_db) as cur:
            cur.execute("SELECT val FROM test_table WHERE id = 1")
            row = cur.fetchone()
            assert row is not None
            assert row[0] == "alpha"

    def test_sqlite_cursor_rollback_on_error(self, tmp_path, monkeypatch):
        monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)

        test_db = str(tmp_path / "rollback_test.db")
        with get_db_cursor(db_path=test_db) as cur:
            cur.execute("CREATE TABLE test_table (id INTEGER PRIMARY KEY, val TEXT)")
            cur.execute("INSERT INTO test_table (val) VALUES (?)", ("persisted",))

        with pytest.raises(ValueError):
            with get_db_cursor(db_path=test_db) as cur:
                cur.execute("INSERT INTO test_table (val) VALUES (?)", ("rolled_back",))
                raise ValueError("Simulated abort")

        with get_db_cursor(db_path=test_db) as cur:
            cur.execute("SELECT COUNT(*) FROM test_table")
            assert cur.fetchone()[0] == 1

    def test_sqlite_cursor_operational_error_propagates_cleanly(self):
        """OperationalError during query execution must propagate without generator RuntimeError."""
        with pytest.raises(sqlite3.OperationalError) as exc_info:
            with get_db_cursor(db_path=":memory:") as cur:
                cur.execute("SELECT * FROM non_existent_table")
        assert "no such table" in str(exc_info.value).lower()

    def test_sqlite_cursor_transient_error_propagates_cleanly(self):
        """Caller-raised transient exception must propagate without generator RuntimeError."""
        with pytest.raises(sqlite3.OperationalError) as exc_info:
            with get_db_cursor(db_path=":memory:") as cur:
                raise sqlite3.OperationalError("database is locked")
        assert "database is locked" in str(exc_info.value)

    def test_sqlite_connection_exception_propagates_cleanly(self):
        """Caller exception inside get_db_connection propagates cleanly without RuntimeError."""
        with pytest.raises(sqlite3.OperationalError) as exc_info:
            with get_db_connection(db_path=":memory:") as conn:
                raise sqlite3.OperationalError("disk I/O error")
        assert "disk I/O error" in str(exc_info.value)


class TestPostgresConnectionAndPooling:
    """Tests for PostgreSQL connection pooling, retry logic, and SSL mode."""

    def test_postgres_pool_creation_enforces_ssl(self, monkeypatch):
        monkeypatch.setenv(
            "SUPABASE_DB_URL",
            "postgresql://postgres:secret@db.supabase.co:5432/postgres",
        )
        reset_pool()

        mock_pool = MagicMock()
        mock_conn = MagicMock()
        mock_pool.connection.return_value.__enter__.return_value = mock_conn

        with patch("psycopg_pool.ConnectionPool", return_value=mock_pool) as mock_pool_cls:
            with get_db_connection() as conn:
                assert conn == mock_conn

            mock_pool_cls.assert_called_once()
            args, kwargs = mock_pool_cls.call_args
            dsn_used = kwargs.get("conninfo") or (args[0] if args else "")
            assert "sslmode=require" in dsn_used

        reset_pool()

    def test_postgres_cursor_lifecycle_commit_and_rollback(self, monkeypatch):
        monkeypatch.setenv(
            "SUPABASE_DB_URL",
            "postgresql://postgres:secret@db.supabase.co:5432/postgres?sslmode=require",
        )
        reset_pool()

        mock_pool = MagicMock()
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value = mock_cur
        mock_pool.connection.return_value.__enter__.return_value = mock_conn

        with patch("psycopg_pool.ConnectionPool", return_value=mock_pool):
            # Normal exit commits
            with get_db_cursor() as cur:
                cur.execute("SELECT 1")
            mock_conn.commit.assert_called_once()

            # Exception rolls back
            mock_conn.reset_mock()
            with pytest.raises(RuntimeError):
                with get_db_cursor() as cur:
                    raise RuntimeError("Failed query")
            mock_conn.rollback.assert_called_once()

        reset_pool()

    def test_postgres_retry_on_transient_failure(self, monkeypatch):
        monkeypatch.setenv(
            "SUPABASE_DB_URL",
            "postgresql://postgres:secret@db.supabase.co:5432/postgres?sslmode=require",
        )
        reset_pool()

        import psycopg

        mock_pool = MagicMock()
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value = mock_cur

        attempts = 0

        def flaky_connection():
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise psycopg.OperationalError("Transient connection refused")
            cm = MagicMock()
            cm.__enter__.return_value = mock_conn
            return cm

        mock_pool.connection.side_effect = flaky_connection

        with patch("psycopg_pool.ConnectionPool", return_value=mock_pool):
            with patch("time.sleep", return_value=None):
                with get_db_cursor() as cur:
                    cur.execute("SELECT 1")

        assert attempts == 2
        mock_conn.commit.assert_called_once()
        reset_pool()

    def test_postgres_cursor_operational_error_propagates_cleanly(self, monkeypatch):
        """Postgres cursor must propagate operational errors without generator RuntimeError."""
        monkeypatch.setenv(
            "SUPABASE_DB_URL",
            "postgresql://postgres:secret@db.supabase.co:5432/postgres?sslmode=require",
        )
        reset_pool()

        import psycopg

        mock_pool = MagicMock()
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value = mock_cur
        mock_pool.connection.return_value.__enter__.return_value = mock_conn

        with patch("psycopg_pool.ConnectionPool", return_value=mock_pool):
            with pytest.raises(psycopg.OperationalError) as exc_info:
                with get_db_cursor() as cur:
                    raise psycopg.OperationalError("Simulated query failure")
            assert "Simulated query failure" in str(exc_info.value)
            mock_conn.rollback.assert_called_once()

        reset_pool()

    def test_postgres_connection_operational_error_propagates_cleanly(self, monkeypatch):
        """Postgres connection context must propagate exceptions without generator RuntimeError."""
        monkeypatch.setenv(
            "SUPABASE_DB_URL",
            "postgresql://postgres:secret@db.supabase.co:5432/postgres?sslmode=require",
        )
        reset_pool()

        import psycopg

        mock_pool = MagicMock()
        mock_conn = MagicMock()
        mock_pool.connection.return_value.__enter__.return_value = mock_conn

        with patch("psycopg_pool.ConnectionPool", return_value=mock_pool):
            with pytest.raises(psycopg.OperationalError) as exc_info:
                with get_db_connection() as conn:
                    raise psycopg.OperationalError("Simulated connection-level failure")
            assert "Simulated connection-level failure" in str(exc_info.value)

        reset_pool()


class TestDirectConnectAndReset:
    """Tests for connect_postgres kwargs and reset_pool SQLite cache clearing."""

    def test_connect_postgres_passes_kwargs(self, monkeypatch):
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/mydb")
        with patch("psycopg.connect") as mock_connect:
            mock_connect.return_value = MagicMock()
            conn = connect_postgres(autocommit=True, row_factory="custom")
            mock_connect.assert_called_once()
            args, kwargs = mock_connect.call_args
            assert "sslmode=require" in args[0]
            assert kwargs.get("autocommit") is True
            assert kwargs.get("row_factory") == "custom"

    def test_connect_postgres_direct_dsn_with_kwargs(self):
        with patch("psycopg.connect") as mock_connect:
            mock_connect.return_value = MagicMock()
            conn = connect_postgres("postgresql://other:5432/db", autocommit=True)
            mock_connect.assert_called_once()
            args, kwargs = mock_connect.call_args
            assert args[0] == "postgresql://other:5432/db?sslmode=require"
            assert kwargs.get("autocommit") is True

    def test_reset_pool_clears_sqlite_cache(self, monkeypatch):
        monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)

        with get_db_connection(db_path=":memory:") as conn:
            assert conn is not None

        assert hasattr(_sqlite_cache, "conn")
        assert hasattr(_sqlite_cache, "db_path")

        reset_pool()

        assert not hasattr(_sqlite_cache, "conn")
        assert not hasattr(_sqlite_cache, "db_path")

