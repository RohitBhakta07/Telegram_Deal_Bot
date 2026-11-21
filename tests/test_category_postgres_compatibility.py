"""Test category repository compatibility with PostgreSQL connections."""
import pytest
from unittest.mock import MagicMock
from database import category_repository as repo, db_manager


class FakePgCursor:
    """Simulates a psycopg cursor that does NOT have lastrowid."""
    def __init__(self):
        self._executed = []
        self._rows = []

    def execute(self, sql, params=None):
        self._executed.append((sql, params))
        if "RETURNING" in sql.upper():
            self._rows.append((42,))
        elif "SELECT VALUE FROM TREE_METADATA" in sql.upper():
            self._rows.append(("1",))
        return self

    def fetchone(self):
        if self._rows:
            return self._rows.pop(0)
        return None

    def fetchall(self):
        r = list(self._rows)
        self._rows.clear()
        return r

    def close(self):
        pass


class FakePgConnection:
    """Simulates a psycopg connection wrapped in db_manager._PGConnectionProxy."""
    def __init__(self):
        self.cursor_obj = FakePgCursor()

    def cursor(self, *args, **kwargs):
        return db_manager._PGCursorProxy(self.cursor_obj)

    def execute(self, sql, params=None):
        cur = self.cursor()
        return cur.execute(sql, params)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


def test_pg_cursor_proxy_has_lastrowid_and_returns_proxy():
    fake = FakePgCursor()
    proxy = db_manager._PGCursorProxy(fake)
    # Must have lastrowid attribute
    assert hasattr(proxy, "lastrowid")
    # execute must return proxy, not underlying raw cursor
    ret = proxy.execute("SELECT 1")
    assert ret is proxy


def test_add_category_postgres_cursor_without_lastrowid():
    """Verify add_category succeeds using RETURNING id when cursor has no native lastrowid."""
    conn = FakePgConnection()
    cat_id = repo.add_category("Electronics", search_role="group", conn=conn)
    assert cat_id == 42
    # Verify RETURNING id was included in INSERT
    executed_sqls = [sql for sql, _ in conn.cursor_obj._executed]
    assert any("RETURNING ID" in sql.upper() for sql in executed_sqls)


def test_search_scheduler_record_result_query_qualifies_search_target_state():
    """Verify that search_target_state ON CONFLICT in search_scheduler uses table-qualified search_target_state.last_success_at to prevent ambiguous column reference error in PostgreSQL."""
    import inspect
    from analyzer import search_scheduler
    source = inspect.getsource(search_scheduler.record_result)
    assert "search_target_state.last_success_at" in source

