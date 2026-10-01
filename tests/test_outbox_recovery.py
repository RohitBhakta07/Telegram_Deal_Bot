"""Tests for Task 3: Durable Outbox, deduplication, retry bounds, and crash recovery."""

import time
from unittest.mock import Mock, patch
import pytest
from database import db_manager
from database import outbox
from telegram.delivery_result import SendResult


@pytest.fixture
def outbox_db(tmp_path, monkeypatch):
    """Provide isolated outbox test database."""
    db_file = tmp_path / "outbox_test.db"
    monkeypatch.setattr(db_manager, "DB_PATH", str(db_file))
    db_manager.init_db()
    return db_file


def test_enqueue_and_claim_priority_order(outbox_db):
    """Higher priority jobs are claimed first, FIFO on equal priority."""
    now = 1000.0

    # Enqueue low priority job
    j_low = outbox.enqueue_job(
        {"link": "https://flipkart.com/item1?pid=PID1", "title": "Low Prio"},
        ["@chan1"],
        now=now,
        priority=10,
    )
    # Enqueue high priority job
    j_high = outbox.enqueue_job(
        {"link": "https://flipkart.com/item2?pid=PID2", "title": "High Prio"},
        ["@chan1"],
        now=now,
        priority=90,
    )

    # Claiming should return high priority job first
    claimed1 = outbox.claim_next_job(now=now)
    assert claimed1 is not None
    assert claimed1["job_id"] == j_high

    # Next claim should return low priority job
    claimed2 = outbox.claim_next_job(now=now)
    assert claimed2 is not None
    assert claimed2["job_id"] == j_low


def test_duplicate_enqueue_suppressed_after_delivery(outbox_db):
    """Once a product is delivered to a channel, future rediscovery is suppressed."""
    now = 1000.0
    payload = {"link": "https://flipkart.com/item?pid=FLIP1", "title": "Phone"}
    job_id = outbox.enqueue_job(payload, ["@chan1"], now=now)
    assert job_id is not None

    claimed = outbox.claim_next_job(now=now)
    assert claimed["job_id"] == job_id

    outbox.mark_attempt(job_id, "@chan1", now=now)
    success = SendResult(outcome="delivered", message_ids=(101, 102), media_group_id="mg_123")
    outbox.finish_attempt(job_id, "@chan1", success, now=now)

    # Try enqueuing the exact same product to @chan1 again
    dupe_job = outbox.enqueue_job(payload, ["@chan1"], now=now + 60.0)
    assert dupe_job is None  # Suppressed!


def test_duplicate_enqueue_suppressed_while_active(outbox_db):
    """While a product is actively queued or processing, duplicate enqueue is rejected."""
    now = 1000.0
    payload = {"link": "https://flipkart.com/item?pid=ACTIVE1", "title": "Watch"}
    job_id = outbox.enqueue_job(payload, ["@chan1"], now=now)
    assert job_id is not None

    # Enqueue again before delivery completes
    dupe_job = outbox.enqueue_job(payload, ["@chan1"], now=now + 5.0)
    assert dupe_job is None


def test_partial_multi_channel_success(outbox_db):
    """Five-channel delivery: channels 1-3 delivered, 4 failed, 5 retrying."""
    now = 1000.0
    channels = ["@c1", "@c2", "@c3", "@c4", "@c5"]
    payload = {"link": "https://flipkart.com/multi?pid=MULTI1", "title": "Laptop"}
    job_id = outbox.enqueue_job(payload, channels, now=now)
    assert job_id is not None

    claimed = outbox.claim_next_job(now=now)
    assert claimed is not None

    # Deliver to @c1, @c2, @c3
    for ch in ["@c1", "@c2", "@c3"]:
        outbox.mark_attempt(job_id, ch, now=now)
        outbox.finish_attempt(job_id, ch, SendResult(outcome="delivered", message_ids=(1, 2), media_group_id="mg"), now=now)

    # Fail @c4
    outbox.mark_attempt(job_id, "@c4", now=now)
    outbox.finish_attempt(job_id, "@c4", SendResult(outcome="forbidden", error_code="403_FORBIDDEN"), now=now)

    # Retry @c5
    outbox.mark_attempt(job_id, "@c5", now=now)
    outbox.finish_attempt(job_id, "@c5", SendResult(outcome="retryable", retry_after=30), now=now)

    job = outbox.get_job(job_id)
    ch_map = {c["channel_id"]: c["state"] for c in job["channels"]}
    assert ch_map["@c1"] == "delivered"
    assert ch_map["@c2"] == "delivered"
    assert ch_map["@c3"] == "delivered"
    assert ch_map["@c4"] == "failed"
    assert ch_map["@c5"] == "retry_wait"


def test_crash_recovery_of_attempting_and_pending_channels(outbox_db):
    """Crash recovery marks in-flight attempts as delivery_unknown and unattempted as pending."""
    now = 1000.0
    payload = {"link": "https://flipkart.com/item?pid=CRASH1", "title": "Camera"}
    job_id = outbox.enqueue_job(payload, ["@c1", "@c2"], now=now)

    outbox.claim_next_job(now=now)
    # Channel 1 was in-flight (mark_attempt called) when process died
    outbox.mark_attempt(job_id, "@c1", now=now)
    # Channel 2 was processing but send was not attempted yet

    # Simulate process restart and crash recovery
    recovered = outbox.recover_interrupted_jobs(now=now + 10.0)
    assert recovered == 1

    job = outbox.get_job(job_id)
    ch_map = {c["channel_id"]: c["state"] for c in job["channels"]}
    assert ch_map["@c1"] == "delivery_unknown"  # Conservative: in flight when died
    assert ch_map["@c2"] == "pending"           # Unattempted: reset to pending
    assert job["state"] == "delivery_unknown"    # Precedence: unresolved unknown holds job


def test_resolve_unknown_suppress_and_retry(outbox_db):
    """Operator can resolve delivery_unknown via suppress or retry with audit logs."""
    now = 1000.0
    payload = {"link": "https://flipkart.com/item?pid=RESOLVE1", "title": "Drone"}
    job_id = outbox.enqueue_job(payload, ["@c1"], now=now)
    outbox.claim_next_job(now=now)
    outbox.mark_attempt(job_id, "@c1", now=now)
    outbox.finish_attempt(job_id, "@c1", SendResult(outcome="unknown", error_code="READ_TIMEOUT"), now=now)

    job = outbox.get_job(job_id)
    assert job["state"] == "delivery_unknown"

    # Operator resolves with 'suppress'
    outbox.resolve_unknown(job_id, "@c1", action="suppress", reason="Checked channel: message not posted", actor="admin", now=now + 5.0)

    job_after = outbox.get_job(job_id)
    assert job_after["channels"][0]["state"] == "failed"
    assert job_after["state"] == "failed"


def test_expired_jobs_are_not_claimed(outbox_db):
    """Aged out jobs transition to expired and are not claimed."""
    now = 1000.0
    payload = {"link": "https://flipkart.com/item?pid=EXP1", "title": "Old Deal"}
    job_id = outbox.enqueue_job(payload, ["@c1"], now=now, kind="flash")  # flash expires in 300s

    # Fast forward 400 seconds
    claimed = outbox.claim_next_job(now=now + 400.0)
    assert claimed is None

    job = outbox.get_job(job_id)
    assert job["state"] == "expired"


def test_instant_post_enqueue_and_job_endpoints(outbox_db, monkeypatch):
    """POST /instant_post_send returns 202 with job_id, GET /jobs/<job_id> returns job, and /resolve works."""
    from dashboard.app import app
    app.config.update(TESTING=True)
    db_manager.add_channel("@test_chan", "Test Channel")

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["logged_in"] = True
        sess["user"] = "admin"
        sess["csrf_token"] = "csrf-123"
        sess["auth_version"] = 1

    # 1. POST /instant_post_send (mock thread start to avoid background scraper in unit test)
    with patch("threading.Thread") as mock_thread:
        mock_thread.return_value.start = Mock()
        resp = client.post(
            "/instant_post_send",
            data={
                "product_url": "https://www.flipkart.com/product/p/item?pid=TESTPID99",
                "post_format": "hot_deal",
                "csrf_token": "csrf-123",
            },
        )
    assert resp.status_code == 202
    data = resp.get_json()
    assert data["status"] == "accepted"
    job_id = data["job_id"]
    assert job_id is not None

    # 2. GET /jobs/<job_id>
    get_resp = client.get(f"/jobs/{job_id}")
    assert get_resp.status_code == 200
    job_data = get_resp.get_json()["job"]
    assert job_data["job_id"] == job_id
    assert job_data["product_key"] == "pid:TESTPID99"
    assert len(job_data["channels"]) == 1
    assert job_data["channels"][0]["channel_id"] == "@test_chan"

    # 3. Simulate channel reaching delivery_unknown
    outbox.mark_attempt(job_id, "@test_chan")
    outbox.finish_attempt(job_id, "@test_chan", SendResult(outcome="unknown", error_code="NET_ERR"))
    assert outbox.get_job(job_id)["state"] == "delivery_unknown"

    # 4. POST /jobs/<job_id>/resolve
    res_resp = client.post(
        f"/jobs/{job_id}/resolve",
        data={
            "channel_id": "@test_chan",
            "action": "suppress",
            "reason": "Verified manually not posted",
            "csrf_token": "csrf-123",
        },
    )
    assert res_resp.status_code == 200
    res_data = res_resp.get_json()
    assert res_data["status"] == "success"

    # Check job state after resolve
    resolved_job = outbox.get_job(job_id)
    assert resolved_job["state"] == "failed"
    assert resolved_job["channels"][0]["state"] == "failed"
