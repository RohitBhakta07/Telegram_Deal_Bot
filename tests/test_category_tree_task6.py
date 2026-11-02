"""Unit and integration tests for Task 6:
- Canonical repeat protection (pid: / itm:)
- Same product with different URLs or tracking affiliate parameters treated as identical
- Simultaneous discoveries / atomic claims preventing duplicate posts
- Partial channel delivery: delivered to Channel A remains eligible for Channel B
- Receipt persistence after history cleanup (sent_deals cleanup does not expire receipts)
- Ambiguous delivery / timeout handling (marked unknown, blocks blind resend, requires operator reconciliation)
- Interrupted claim crash recovery (reserved released, sending marked unknown)
- Actual publisher entrypoint demonstration
"""
import json
import sqlite3
import time
from unittest.mock import Mock, patch

import pytest

from database import db_manager, migrations, outbox
from publishing import publish_deal
from telegram.delivery_result import SendResult


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    """Set up an isolated database with schema v3 and test channels."""
    db_file = tmp_path / "test_task6.db"
    db_path = str(db_file)
    monkeypatch.setattr(db_manager, "DB_PATH", db_path)
    migrations.run_migrations(db_path)

    # Insert test channels
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("INSERT OR REPLACE INTO channels (channel_id, channel_name) VALUES ('-1001111111', 'Channel A')")
    cur.execute("INSERT OR REPLACE INTO channels (channel_id, channel_name) VALUES ('-1002222222', 'Channel B')")
    conn.commit()
    conn.close()

    # Mock credential check so publishing is enabled
    monkeypatch.setattr("credential_recovery.require_usable_key", lambda: None)

    return db_path


class TestCanonicalRepeatProtection:
    def test_same_pid_different_tracking_url_treated_as_same_product(self, isolated_db, monkeypatch):
        """Same PID with different URLs or affiliate tags is published only once per channel."""
        deal_1 = {
            "title": "Nike Shoes Model 1",
            "link": "https://www.flipkart.com/product/p/itmf1234?pid=SHOENIKE01&affid=partner1&utm_source=google",
            "price": "₹2,499",
            "image": "https://img.flipkart.com/1.jpg",
        }
        deal_2 = {
            "title": "Nike Shoes Model 1 Diff Link",
            "link": "https://www.flipkart.com/other-slug/p/itm_diff?pid=shoenike01&affid=partner2&campaign=summer",
            "price": "₹2,499",
            "image": "https://img.flipkart.com/1.jpg",
        }

        posted_channels = []

        def mock_post_deal(send_fn, channel_id, message, deal):
            posted_channels.append(channel_id)
            return SendResult(outcome="delivered", message_ids=[101, 102], media_group_id="mg_1")

        monkeypatch.setattr("publishing.post_deal_message", mock_post_deal)

        # 1. Publish deal 1 -> delivered to both channels A and B
        sent_1 = publish_deal(deal_1, "Message 1", "https://aff.link/1", "Shoes", "normal")
        assert sent_1 == 2
        assert len(posted_channels) == 2
        assert set(posted_channels) == {"-1001111111", "-1002222222"}

        posted_channels.clear()

        # 2. Publish deal 2 (different URL, same canonical PID) -> duplicate blocked
        sent_2 = publish_deal(deal_2, "Message 2", "https://aff.link/2", "Shoes", "normal")
        assert sent_2 == 0
        assert len(posted_channels) == 0

        # Producer link check must also recognise it as already sent
        assert db_manager.is_link_already_sent(deal_2["link"]) is True

    def test_simultaneous_discoveries_atomic_claim_collision(self, isolated_db):
        """Concurrent workers attempting to claim the same product/channel collision-block."""
        pkey = "pid:CONCURRENTPID1"
        ch = "-1001111111"

        # Worker 1 claims
        acquired_1, status_1 = outbox.claim_channel(pkey, ch, job_id="worker_job_1")
        assert acquired_1 is True
        assert status_1 == "claimed"

        # Worker 2 attempts to claim while Worker 1 has it reserved
        acquired_2, status_2 = outbox.claim_channel(pkey, ch, job_id="worker_job_2")
        assert acquired_2 is False
        assert status_2 == "blocked_reserved"

        # Worker 1 transitions to sending
        assert outbox.mark_claim_sending(pkey, ch, job_id="worker_job_1") is True

        # Worker 2 attempts again while Worker 1 is sending
        acquired_3, status_3 = outbox.claim_channel(pkey, ch, job_id="worker_job_2")
        assert acquired_3 is False
        assert status_3 == "blocked_sending"

        # Same owner must not reacquire a claim after sending started.
        acquired_self, status_self = outbox.claim_channel(pkey, ch, job_id="worker_job_1")
        assert acquired_self is False
        assert status_self == "blocked_sending"

    def test_partial_channel_delivery_remains_eligible_for_remaining_channel(self, isolated_db, monkeypatch):
        """A deal delivered to Channel A but failing on Channel B remains eligible only for Channel B."""
        deal = {
            "title": "Puma Sneaker",
            "link": "https://www.flipkart.com/p/1?pid=PUMA001",
            "price": "₹1,999",
        }

        # Simulate success for Channel A, failure for Channel B
        def mock_post_deal(send_fn, channel_id, message, deal):
            if channel_id == "-1001111111":
                return SendResult(outcome="delivered", message_ids=[201], media_group_id="mg_2")
            else:
                return SendResult(outcome="retryable", error_code="NetworkDrop")

        monkeypatch.setattr("publishing.post_deal_message", mock_post_deal)

        sent_round_1 = publish_deal(deal, "Puma Deal", "https://aff.link/puma", "Shoes", "normal")
        assert sent_round_1 == 1

        # Channel A is permanently recorded
        pkey = "pid:PUMA001"
        assert outbox.is_product_delivered_to_channel(pkey, "-1001111111") is True
        assert outbox.is_product_delivered_to_channel(pkey, "-1002222222") is False

        # Producer filter recognizes it is NOT delivered to all channels
        assert db_manager.is_link_already_sent(deal["link"]) is False

        # Round 2: Channel B succeeds
        attempted_channels = []

        def mock_post_deal_round2(send_fn, channel_id, message, deal):
            attempted_channels.append(channel_id)
            return SendResult(outcome="delivered", message_ids=[202], media_group_id="mg_3")

        monkeypatch.setattr("publishing.post_deal_message", mock_post_deal_round2)

        sent_round_2 = publish_deal(deal, "Puma Deal Retry", "https://aff.link/puma", "Shoes", "normal")
        assert sent_round_2 == 1
        assert attempted_channels == ["-1002222222"]  # Only Channel B was attempted!

        # Now delivered to both
        assert outbox.is_product_delivered_to_channel(pkey, "-1002222222") is True
        assert db_manager.is_link_already_sent(deal["link"]) is True

    def test_receipt_persistence_after_history_cleanup(self, isolated_db, monkeypatch):
        """Permanent receipts survive sent_deals cleanup and prevent duplicate posts."""
        deal = {
            "title": "Adidas Ultraboost",
            "link": "https://www.flipkart.com/p/1?pid=ADIDAS999",
            "price": "₹5,999",
        }

        monkeypatch.setattr(
            "publishing.post_deal_message",
            lambda *args, **kwargs: SendResult(outcome="delivered", message_ids=[301])
        )

        sent = publish_deal(deal, "Adidas", "https://aff.link/ad", "Shoes", "normal")
        assert sent == 2

        # Verify initial delivery receipt
        pkey = "pid:ADIDAS999"
        assert outbox.is_product_delivered_to_channel(pkey, "-1001111111") is True

        # Simulate aggressive history cleanup (clearing sent_deals and channel_deliveries)
        db_manager.delete_oldest_deals(count=100)

        # Receipt must STILL be intact and block duplicate
        assert outbox.is_product_delivered_to_channel(pkey, "-1001111111") is True
        assert db_manager.is_link_already_sent(deal["link"]) is True

        sent_after_cleanup = publish_deal(deal, "Adidas Resend", "https://aff.link/ad", "Shoes", "normal")
        assert sent_after_cleanup == 0

    def test_ambiguous_delivery_and_operator_reconciliation(self, isolated_db, monkeypatch):
        """A timeout or unknown outcome transitions claim to delivery_unknown and blocks blind resend."""
        deal = {
            "title": "Smart Watch",
            "link": "https://www.flipkart.com/p/1?pid=WATCH123",
            "price": "₹1,499",
        }

        # Simulate network timeout during send to Channel A
        def mock_post_deal(send_fn, channel_id, message, deal):
            if channel_id == "-1001111111":
                raise TimeoutError("Connection to Telegram timed out")
            return SendResult(outcome="delivered", message_ids=[401])

        monkeypatch.setattr("publishing.post_deal_message", mock_post_deal)

        sent = publish_deal(deal, "Watch", "https://aff.link/w", "Gadgets", "normal")
        # Only Channel B was delivered; Channel A timed out
        assert sent == 1

        pkey = "pid:WATCH123"
        # Claim for Channel A must now be delivery_unknown
        unresolved = outbox.get_unresolved_claims()
        watch_claims = [c for c in unresolved if c["product_key"] == pkey and c["channel_id"] == "-1001111111"]
        assert len(watch_claims) == 1
        assert watch_claims[0]["state"] == "delivery_unknown"

        # Subsequent publish attempt for Channel A must be BLOCKED
        acquired, status = outbox.claim_channel(pkey, "-1001111111", job_id="retry_job")
        assert acquired is False
        assert status == "blocked_unknown"

        # Operator reconciles: confirms the post actually reached the channel
        reconciled = outbox.resolve_claim(
            product_key=pkey,
            channel_id="-1001111111",
            action="confirm_delivered",
            reason="Verified telegram message exists in channel",
            actor="admin_rohit",
        )
        assert reconciled is True

        # Now permanently recorded as delivered
        assert outbox.is_product_delivered_to_channel(pkey, "-1001111111") is True
        assert len(outbox.get_unresolved_claims()) == 0

    def test_crash_recovery_of_interrupted_claims(self, isolated_db):
        """Reserved claims are released on crash recovery; sending claims become delivery_unknown."""
        pkey1 = "pid:CRASH1"
        pkey2 = "pid:CRASH2"
        ch = "-1001111111"

        # Claim 1: reserved but not sent
        outbox.claim_channel(pkey1, ch, job_id="job_reserved")

        # Claim 2: was in the middle of sending
        outbox.claim_channel(pkey2, ch, job_id="job_sending")
        outbox.mark_claim_sending(pkey2, ch, job_id="job_sending")

        # Process crashes and restarts -> call recover_interrupted_claims
        recovered = outbox.recover_interrupted_claims(now=1000.0)
        assert recovered == 2

        # Claim 1 was un-sent; it should be released and re-claimable
        acq_1, stat_1 = outbox.claim_channel(pkey1, ch, job_id="new_job_1")
        assert acq_1 is True
        assert stat_1 == "claimed"

        # Claim 2 was in-flight sending; it is held as delivery_unknown
        acq_2, stat_2 = outbox.claim_channel(pkey2, ch, job_id="new_job_2")
        assert acq_2 is False
        assert stat_2 == "blocked_unknown"
