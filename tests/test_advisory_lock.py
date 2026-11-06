"""Tests for distributed PostgreSQL advisory lock in WorkerLock."""

import pytest
from unittest.mock import MagicMock
from runtime_lock import WorkerLock, WorkerAlreadyRunningError


def test_advisory_lock_invoked_when_postgres(monkeypatch):
    monkeypatch.setattr("database.engine.is_postgres", lambda: True)
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = (True,)
    mock_conn.cursor.return_value = mock_cursor
    # Support both get_db_connection and connect_postgres
    monkeypatch.setattr("database.engine.get_db_connection", lambda: mock_conn)
    monkeypatch.setattr("database.engine.connect_postgres", lambda: mock_conn)

    lock = WorkerLock()
    assert lock.acquire()
    mock_cursor.execute.assert_called_with("SELECT pg_try_advisory_lock(%s)", (0x4445414C,))


def test_advisory_lock_conflict_raises_error(monkeypatch):
    monkeypatch.setattr("database.engine.is_postgres", lambda: True)
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = (False,)
    mock_conn.cursor.return_value = mock_cursor
    monkeypatch.setattr("database.engine.get_db_connection", lambda: mock_conn)
    monkeypatch.setattr("database.engine.connect_postgres", lambda: mock_conn)

    lock = WorkerLock()
    with pytest.raises(WorkerAlreadyRunningError, match="advisory lock"):
        lock.acquire()


def test_advisory_lock_release_unlocks(monkeypatch):
    monkeypatch.setattr("database.engine.is_postgres", lambda: True)
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = (True,)
    mock_conn.cursor.return_value = mock_cursor
    monkeypatch.setattr("database.engine.get_db_connection", lambda: mock_conn)
    monkeypatch.setattr("database.engine.connect_postgres", lambda: mock_conn)

    lock = WorkerLock()
    assert lock.acquire()
    lock.release()
    mock_cursor.execute.assert_called_with("SELECT pg_advisory_unlock(%s)", (0x4445414C,))

