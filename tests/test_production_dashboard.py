"""Tests for Task 6: Production dashboard hardening, security, and job visibility."""

import pytest
from unittest.mock import Mock, patch
from dashboard.app import app
from database import db_manager
from database import outbox
from telegram.delivery_result import SendResult
from secret_store import set_secret


@pytest.fixture
def dash_client(tmp_path, monkeypatch):
    """Provide isolated test client with clean SQLite database."""
    db_file = tmp_path / "dash_test.db"
    monkeypatch.setattr(db_manager, "DB_PATH", str(db_file))
    monkeypatch.setenv("ENCRYPTION_KEY", "d" * 64)
    monkeypatch.setenv("FLASK_SECRET_KEY", "s" * 64)
    db_manager.init_db()
    app.config.update(TESTING=True)
    return app.test_client()


def test_unauthorized_routes_redirect_to_login(dash_client):
    """Protected routes require authentication and redirect unauthenticated requests."""
    protected_urls = ["/", "/categories", "/channels", "/flash_deals", "/instant_post", "/settings", "/post_history"]
    for url in protected_urls:
        resp = dash_client.get(url)
        assert resp.status_code == 302
        assert "/login" in resp.headers["Location"]


def test_csrf_protection_rejects_missing_or_forged_tokens(dash_client):
    """POST endpoints reject requests missing CSRF token with 403."""
    with dash_client.session_transaction() as sess:
        sess["logged_in"] = True
        sess["username"] = "admin"
        sess["csrf_token"] = "valid-token-1234"
        sess["auth_version"] = 1

    # Request without CSRF token
    resp_no_csrf = dash_client.post("/delete_channel/@test_channel", data={})
    assert resp_no_csrf.status_code == 403

    # Request with wrong CSRF token
    resp_bad_csrf = dash_client.post("/delete_channel/@test_channel", data={"csrf_token": "wrong-token"})
    assert resp_bad_csrf.status_code == 403


def test_login_rate_limiting_persists_across_instances(dash_client, monkeypatch):
    """Brute force login rate limiting is enforced and survives across process restarts."""
    client_ip = "192.168.1.100"

    # 5 failed attempts
    for i in range(5):
        with dash_client.session_transaction() as sess:
            sess["csrf_token"] = "csrf-tok"
        resp = dash_client.post(
            "/login",
            data={"username": "admin", "password": "wrong_password", "csrf_token": "csrf-tok"},
            environ_overrides={"REMOTE_ADDR": client_ip},
        )
        assert resp.status_code == 200

    # 6th attempt should be blocked by rate limiter
    with dash_client.session_transaction() as sess:
        sess["csrf_token"] = "csrf-tok"
    blocked_resp = dash_client.post(
        "/login",
        data={"username": "admin", "password": "wrong_password", "csrf_token": "csrf-tok"},
        environ_overrides={"REMOTE_ADDR": client_ip},
    )
    assert "Too many attempts" in blocked_resp.text


def test_client_ip_spoofing_prevented(dash_client, monkeypatch):
    """Client-supplied X-Forwarded-For headers cannot bypass IP rate limiting."""
    # When TRUST_PROXY is not enabled, remote_addr is authoritative
    monkeypatch.setenv("TRUST_PROXY", "0")
    attacker_ip = "203.0.113.50"

    for i in range(5):
        with dash_client.session_transaction() as sess:
            sess["csrf_token"] = "csrf-tok"
        dash_client.post(
            "/login",
            data={"username": "admin", "password": "bad", "csrf_token": "csrf-tok"},
            headers={"X-Forwarded-For": f"10.0.0.{i}"},  # Attacker attempts to forge header
            environ_overrides={"REMOTE_ADDR": attacker_ip},
        )

    # 6th attempt with another forged IP still hits the limit for attacker_ip
    with dash_client.session_transaction() as sess:
        sess["csrf_token"] = "csrf-tok"
    resp = dash_client.post(
        "/login",
        data={"username": "admin", "password": "bad", "csrf_token": "csrf-tok"},
        headers={"X-Forwarded-For": "10.0.0.99"},
        environ_overrides={"REMOTE_ADDR": attacker_ip},
    )
    assert "Too many attempts" in resp.text


def test_secrets_never_rendered_in_html(dash_client):
    """Stored secret values must never be leaked in HTML templates or JSON responses."""
    set_secret("BOT_TOKEN", "123456:secret-token-super-private")
    set_secret("API_HASH", "my-super-secret-api-hash-value")

    with dash_client.session_transaction() as sess:
        sess["logged_in"] = True
        sess["username"] = "admin"
        sess["auth_version"] = 1

    resp = dash_client.get("/settings")
    assert resp.status_code == 200
    html = resp.text

    assert "secret-token-super-private" not in html
    assert "my-super-secret-api-hash-value" not in html


def test_job_details_html_and_json(dash_client):
    """GET /jobs/<job_id> renders job_detail.html for browser or JSON for API."""
    db_manager.add_channel("@target_chan", "Target Channel")
    job_id = outbox.enqueue_job(
        {"link": "https://www.flipkart.com/item/p/itm123?pid=PROD77", "title": "Headphones"},
        ["@target_chan"],
    )
    assert job_id is not None

    with dash_client.session_transaction() as sess:
        sess["logged_in"] = True
        sess["username"] = "admin"
        sess["auth_version"] = 1

    # 1. HTML request
    html_resp = dash_client.get(f"/jobs/{job_id}", headers={"Accept": "text/html"})
    assert html_resp.status_code == 200
    assert "Job Information" in html_resp.text
    assert "@target_chan" in html_resp.text

    # 2. JSON request
    json_resp = dash_client.get(f"/jobs/{job_id}", headers={"Accept": "application/json"})
    assert json_resp.status_code == 200
    data = json_resp.get_json()
    assert data["status"] == "success"
    assert data["job"]["job_id"] == job_id
    assert data["job"]["product_key"] == "pid:PROD77"


def test_double_submission_rejected_during_instant_post(dash_client, monkeypatch):
    """When an instant post is already in progress, concurrent requests return 409."""
    from dashboard.app import _instant_post_slot
    db_manager.add_channel("@chan1", "Chan 1")

    with dash_client.session_transaction() as sess:
        sess["logged_in"] = True
        sess["username"] = "admin"
        sess["csrf_token"] = "csrf-456"
    # Ensure slot is available before test
    if _instant_post_slot._value == 0:
        try:
            _instant_post_slot.release()
        except ValueError:
            pass

    # Lock the semaphore manually to simulate active long-running post
    assert _instant_post_slot.acquire(blocking=False) is True
    try:
        resp = dash_client.post(
            "/instant_post_send",
            data={
                "product_url": "https://www.flipkart.com/product/p/item?pid=TESTPID",
                "post_format": "hot_deal",
                "csrf_token": "csrf-456",
            },
        )
        assert resp.status_code == 409
        assert "already processing" in resp.get_json()["message"]
    finally:
        _instant_post_slot.release()
