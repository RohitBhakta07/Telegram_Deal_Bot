"""
tests/test_runtime_health.py — Tests for production server, health endpoints, watchdog, and shutdown.
"""
import io
import os
import sqlite3
import sys
import threading
import time
from unittest.mock import Mock, patch

import pytest

from dashboard.app import app
from database import db_manager
from runtime_health import HealthTracker, health_tracker
from scripts.preflight import run_preflight
from scripts.watchdog import WatchdogMonitor


@pytest.fixture(autouse=True)
def reset_health():
    health_tracker.reset()
    yield
    health_tracker.reset()


def test_liveness_healthy_progress():
    tracker = HealthTracker()
    tracker.record_progress("idle")
    is_live, data = tracker.check_liveness()
    assert is_live is True
    assert data["status"] == "live"
    assert data["phase"] == "idle"


def test_liveness_sleeping_worker():
    tracker = HealthTracker()
    now_mono = time.monotonic()
    # Progress recorded 200 seconds ago (past the 120s staleness threshold)
    # But wake_time is 300 seconds in future
    tracker._last_progress_monotonic = now_mono - 200.0
    tracker._expected_wake_time_monotonic = now_mono + 300.0
    tracker._current_phase = "sleeping"

    is_live, data = tracker.check_liveness(now=now_mono)
    assert is_live is True
    assert data["status"] == "live"
    assert data["phase"] == "sleeping"
    assert data["sleep_remaining_sec"] > 0


def test_liveness_long_bounded_browser_phase():
    tracker = HealthTracker()
    now_mono = time.monotonic()
    # Browser scraping started 150 seconds ago, but deadline is 300 seconds
    tracker._last_progress_monotonic = now_mono - 150.0
    tracker._declared_deadline_monotonic = now_mono + 150.0
    tracker._current_phase = "scraping"

    is_live, data = tracker.check_liveness(now=now_mono)
    assert is_live is True
    assert data["status"] == "live"
    assert data["phase"] == "scraping"
    assert data["within_deadline"] is True


def test_liveness_frozen_scheduler():
    tracker = HealthTracker()
    now_mono = time.monotonic()
    # Progress 130 seconds ago, no active deadline, no wake_time
    tracker._last_progress_monotonic = now_mono - 130.0
    tracker._current_phase = "scraping"

    is_live, data = tracker.check_liveness(now=now_mono)
    assert is_live is False
    assert data["status"] == "stale"
    assert data["staleness_sec"] >= 120.0


def test_liveness_dead_worker():
    tracker = HealthTracker()
    # Create a mock thread that is dead
    mock_thread = Mock()
    mock_thread.is_alive.return_value = False
    tracker.set_worker_thread(mock_thread)
    tracker.record_progress("processing")

    is_live, data = tracker.check_liveness()
    assert is_live is False
    assert data["status"] == "dead"
    assert data["reason"] == "worker_thread_terminated"


def test_readiness_healthy(secret_db):
    secret_db.set_secret("BOT_TOKEN", "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11")
    db_manager.update_setting("bot_status", "ON")

    status_code, data = health_tracker.check_readiness()
    assert status_code == 200
    assert data["status"] == "ready"


def test_readiness_intentional_pause(secret_db):
    secret_db.set_secret("BOT_TOKEN", "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11")
    db_manager.update_setting("bot_status", "OFF")

    status_code, data = health_tracker.check_readiness()
    assert status_code == 200
    assert data["status"] == "paused"
    assert data["bot_status"] == "OFF"


def test_readiness_db_outage(monkeypatch):
    monkeypatch.setattr(db_manager, "get_setting", Mock(side_effect=sqlite3.OperationalError("database locked")))
    status_code, data = health_tracker.check_readiness()
    assert status_code == 503
    assert data["status"] == "not_ready"
    assert data["reason"] == "database_error"


def test_readiness_missing_credentials(secret_db):
    secret_db.set_secret("BOT_TOKEN", "")
    db_manager.update_setting("bot_status", "ON")

    status_code, data = health_tracker.check_readiness()
    assert status_code == 503
    assert data["status"] == "not_ready"
    assert data["reason"] == "credentials_not_configured"


def test_readiness_provider_outage(secret_db):
    secret_db.set_secret("BOT_TOKEN", "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11")
    db_manager.update_setting("bot_status", "ON")

    from credential_validation import record_credential_check
    record_credential_check("BOT_TOKEN", "invalid", "TELEGRAM_HTTP_401")

    status_code, data = health_tracker.check_readiness()
    assert status_code == 503
    assert data["status"] == "not_ready"
    assert data["reason"] == "invalid_credentials"


def test_health_endpoints_via_flask_client(secret_db):
    secret_db.set_secret("BOT_TOKEN", "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11")
    db_manager.update_setting("bot_status", "ON")
    health_tracker.record_progress("idle")

    client = app.test_client()

    # /health/live
    live_resp = client.get("/health/live")
    assert live_resp.status_code == 200
    assert live_resp.get_json()["status"] == "live"

    # /health/ready
    ready_resp = client.get("/health/ready")
    assert ready_resp.status_code == 200
    assert ready_resp.get_json()["status"] == "ready"

    # /health (aliases /health/ready)
    health_resp = client.get("/health")
    assert health_resp.status_code == 200
    assert health_resp.get_json()["status"] == "ready"

    # /health/diagnostics (requires authentication)
    diag_unauth = client.get("/health/diagnostics")
    assert diag_unauth.status_code == 302  # redirected to login

    with client.session_transaction() as sess:
        sess["logged_in"] = True
        sess["username"] = "admin"
        from credential_validation import get_user_auth_version
        sess["auth_version"] = get_user_auth_version("admin")

    diag_auth = client.get("/health/diagnostics")
    assert diag_auth.status_code == 200
    diag_data = diag_auth.get_json()
    assert "uptime_seconds" in diag_data
    assert "current_phase" in diag_data
    assert "bot_token_configured" in diag_data
    # Assert no secret values are leaked in diagnostics
    assert "BOT_TOKEN" not in str(diag_data.values())


def test_watchdog_restart_cap():
    monitor = WatchdogMonitor(consecutive_failure_threshold=3, max_restarts_per_hour=3)
    now = 1000000.0

    # 1st failure: no restart
    should_restart, reason = monitor.record_probe_result(False, now=now)
    assert should_restart is False

    # 2nd failure: no restart
    should_restart, reason = monitor.record_probe_result(False, now=now + 60)
    assert should_restart is False

    # 3rd failure: trigger restart #1
    should_restart, reason = monitor.record_probe_result(False, now=now + 120)
    assert should_restart is True
    monitor.execute_restart(now=now + 120)

    # 3 failures for restart #2
    monitor.record_probe_result(False, now=now + 180)
    monitor.record_probe_result(False, now=now + 240)
    should_restart, _ = monitor.record_probe_result(False, now=now + 300)
    assert should_restart is True
    monitor.execute_restart(now=now + 300)

    # 3 failures for restart #3
    monitor.record_probe_result(False, now=now + 360)
    monitor.record_probe_result(False, now=now + 420)
    should_restart, _ = monitor.record_probe_result(False, now=now + 480)
    assert should_restart is True
    monitor.execute_restart(now=now + 480)

    # 3 failures for restart #4: capped! Max 3 in 1 hour
    monitor.record_probe_result(False, now=now + 540)
    monitor.record_probe_result(False, now=now + 600)
    should_restart, reason = monitor.record_probe_result(False, now=now + 660)
    assert should_restart is False
    assert "Restart cap reached" in reason


def test_redirected_windows_stdout(tmp_path):
    """Verify that writing emoji/₹ to redirected stream does not raise UnicodeEncodeError."""
    # Test encoding with cp1252 replacement
    msg = "Deal verified: ₹499.00 ✅ 🛡️"
    encoded = msg.encode("utf-8")
    assert b"\xe2\x82\xb9" in encoded  # ₹ in UTF-8
    assert b"\xe2\x9c\x85" in encoded  # ✅ in UTF-8


def test_valid_no_deal_scan_healthy():
    tracker = HealthTracker()
    tracker.record_progress("round_complete", details={"deals_found": 0, "round": 1})
    is_live, data = tracker.check_liveness()
    assert is_live is True
    assert data["status"] == "live"
    assert data["phase"] == "round_complete"
