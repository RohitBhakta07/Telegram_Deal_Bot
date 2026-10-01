"""Tests for Task 4: Structured Telegram delivery outcomes and failure classification."""

import pytest
from unittest.mock import Mock, patch
import requests

from telegram.delivery_result import SendResult
from telegram.bot import send_telegram_deal_post_structured


def test_two_correct_messages_and_group_succeeds(tmp_path, monkeypatch):
    """Valid Telegram 2-photo album response returns delivered SendResult."""
    f1 = tmp_path / "f1.jpg"
    f2 = tmp_path / "f2.jpg"
    f1.write_bytes(b"dummy1")
    f2.write_bytes(b"dummy2")

    monkeypatch.setattr("telegram.bot._token", lambda: "123456:valid-token")

    mock_resp = Mock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "ok": True,
        "result": [
            {"message_id": 101, "media_group_id": "mg_999", "chat": {"id": -100123456789}},
            {"message_id": 102, "media_group_id": "mg_999", "chat": {"id": -100123456789}},
        ]
    }

    with patch("requests.post", return_value=mock_resp):
        res = send_telegram_deal_post_structured(
            text="Hot Deal",
            chat_id="-100123456789",
            product_image_path=str(f1),
            price_screenshot_path=str(f2),
        )
        assert isinstance(res, SendResult)
        assert res.outcome == "delivered"
        assert res.is_success is True
        assert res.message_ids == (101, 102)
        assert res.media_group_id == "mg_999"


def test_wrong_channel_id_rejected(tmp_path, monkeypatch):
    """If Telegram returned messages for a different channel, outcome is unknown."""
    f1 = tmp_path / "f1.jpg"
    f2 = tmp_path / "f2.jpg"
    f1.write_bytes(b"dummy1")
    f2.write_bytes(b"dummy2")

    monkeypatch.setattr("telegram.bot._token", lambda: "123456:valid-token")

    mock_resp = Mock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "ok": True,
        "result": [
            {"message_id": 101, "media_group_id": "mg_999", "chat": {"id": -999999999}},
            {"message_id": 102, "media_group_id": "mg_999", "chat": {"id": -999999999}},
        ]
    }

    with patch("requests.post", return_value=mock_resp):
        res = send_telegram_deal_post_structured(
            text="Hot Deal",
            chat_id="-100123456789",
            product_image_path=str(f1),
            price_screenshot_path=str(f2),
        )
        assert res.outcome == "unknown"
        assert "CHANNEL_MISMATCH" in (res.error_code or "")


def test_mismatched_media_group_id_treated_as_unknown(tmp_path, monkeypatch):
    """If returned messages do not share media_group_id, album is broken/unknown."""
    f1 = tmp_path / "f1.jpg"
    f2 = tmp_path / "f2.jpg"
    f1.write_bytes(b"dummy1")
    f2.write_bytes(b"dummy2")

    monkeypatch.setattr("telegram.bot._token", lambda: "123456:valid-token")

    mock_resp = Mock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "ok": True,
        "result": [
            {"message_id": 101, "media_group_id": "mg_1", "chat": {"id": -100123456789}},
            {"message_id": 102, "media_group_id": "mg_2", "chat": {"id": -100123456789}},
        ]
    }

    with patch("requests.post", return_value=mock_resp):
        res = send_telegram_deal_post_structured(
            text="Hot Deal",
            chat_id="-100123456789",
            product_image_path=str(f1),
            price_screenshot_path=str(f2),
        )
        assert res.outcome == "unknown"


def test_single_message_response_rejected(tmp_path, monkeypatch):
    """If only 1 message returned instead of 2, album delivery is incomplete."""
    f1 = tmp_path / "f1.jpg"
    f2 = tmp_path / "f2.jpg"
    f1.write_bytes(b"dummy1")
    f2.write_bytes(b"dummy2")

    monkeypatch.setattr("telegram.bot._token", lambda: "123456:valid-token")

    mock_resp = Mock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "ok": True,
        "result": [
            {"message_id": 101, "media_group_id": "mg_1", "chat": {"id": -100123456789}},
        ]
    }

    with patch("requests.post", return_value=mock_resp):
        res = send_telegram_deal_post_structured(
            text="Hot Deal",
            chat_id="-100123456789",
            product_image_path=str(f1),
            price_screenshot_path=str(f2),
        )
        assert res.outcome == "unknown"


def test_rate_limit_429_returns_retryable_with_delay(tmp_path, monkeypatch):
    """HTTP 429 parses retry_after and returns retryable."""
    f1 = tmp_path / "f1.jpg"
    f2 = tmp_path / "f2.jpg"
    f1.write_bytes(b"dummy1")
    f2.write_bytes(b"dummy2")

    monkeypatch.setattr("telegram.bot._token", lambda: "123456:valid-token")

    mock_resp = Mock()
    mock_resp.status_code = 429
    mock_resp.json.return_value = {
        "ok": False,
        "error_code": 429,
        "description": "Too Many Requests: retry after 45",
        "parameters": {"retry_after": 45}
    }

    with patch("requests.post", return_value=mock_resp):
        res = send_telegram_deal_post_structured(
            text="Hot Deal",
            chat_id="-100123456789",
            product_image_path=str(f1),
            price_screenshot_path=str(f2),
        )
        assert res.outcome == "retryable"
        assert res.retry_after == 45


def test_auth_401_returns_invalid_credentials(tmp_path, monkeypatch):
    """HTTP 401 returns invalid_credentials outcome."""
    f1 = tmp_path / "f1.jpg"
    f2 = tmp_path / "f2.jpg"
    f1.write_bytes(b"dummy1")
    f2.write_bytes(b"dummy2")

    monkeypatch.setattr("telegram.bot._token", lambda: "123456:revoked-token")

    mock_resp = Mock()
    mock_resp.status_code = 401
    mock_resp.json.return_value = {"ok": False, "error_code": 401, "description": "Unauthorized"}

    with patch("requests.post", return_value=mock_resp):
        res = send_telegram_deal_post_structured(
            text="Hot Deal",
            chat_id="-100123456789",
            product_image_path=str(f1),
            price_screenshot_path=str(f2),
        )
        assert res.outcome == "invalid_credentials"


def test_forbidden_403_returns_forbidden(tmp_path, monkeypatch):
    """HTTP 403 returns forbidden outcome."""
    f1 = tmp_path / "f1.jpg"
    f2 = tmp_path / "f2.jpg"
    f1.write_bytes(b"dummy1")
    f2.write_bytes(b"dummy2")

    monkeypatch.setattr("telegram.bot._token", lambda: "123456:valid-token")

    mock_resp = Mock()
    mock_resp.status_code = 403
    mock_resp.json.return_value = {"ok": False, "error_code": 403, "description": "Forbidden"}

    with patch("requests.post", return_value=mock_resp):
        res = send_telegram_deal_post_structured(
            text="Hot Deal",
            chat_id="-100123456789",
            product_image_path=str(f1),
            price_screenshot_path=str(f2),
        )
        assert res.outcome == "forbidden"


def test_read_timeout_treated_as_unknown(tmp_path, monkeypatch):
    """ReadTimeout after submission might have succeeded on Telegram => outcome unknown."""
    f1 = tmp_path / "f1.jpg"
    f2 = tmp_path / "f2.jpg"
    f1.write_bytes(b"dummy1")
    f2.write_bytes(b"dummy2")

    monkeypatch.setattr("telegram.bot._token", lambda: "123456:valid-token")

    with patch("requests.post", side_effect=requests.exceptions.ReadTimeout("Timed out reading response")):
        res = send_telegram_deal_post_structured(
            text="Hot Deal",
            chat_id="-100123456789",
            product_image_path=str(f1),
            price_screenshot_path=str(f2),
        )
        assert res.outcome == "unknown"
        assert "READ_TIMEOUT" in (res.error_code or "")


def test_connect_timeout_treated_as_retryable(tmp_path, monkeypatch):
    """ConnectTimeout proven to fail before connection was made is retryable."""
    f1 = tmp_path / "f1.jpg"
    f2 = tmp_path / "f2.jpg"
    f1.write_bytes(b"dummy1")
    f2.write_bytes(b"dummy2")

    monkeypatch.setattr("telegram.bot._token", lambda: "123456:valid-token")

    with patch("requests.post", side_effect=requests.exceptions.ConnectTimeout("Connection timed out")):
        res = send_telegram_deal_post_structured(
            text="Hot Deal",
            chat_id="-100123456789",
            product_image_path=str(f1),
            price_screenshot_path=str(f2),
        )
        assert res.outcome == "retryable"
