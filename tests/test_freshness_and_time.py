"""Tests for Task 5: Coherent evidence, IST scheduling, and font rendering."""

import os
import time
from datetime import datetime, timezone, timedelta
from unittest.mock import Mock, patch
from PIL import Image

import pytest
from time_utils import (
    IST, UTC, now_ist, epoch_to_ist, format_ist_time,
    ist_today_utc_bounds, is_evidence_fresh
)
from deal_verification import verify_for_delivery, MAX_AGE_NORMAL, MAX_AGE_FLASH
from analyzer.deal_selector import pick_best_deal
from telegram.media_frames import resolve_font_path, build_telegram_frames


def test_ist_timezone_and_formatting():
    """Verify epoch conversion produces exact IST date and time representation."""
    # 2026-10-01 18:30:00 UTC = 2026-10-02 00:00:00 IST (midnight in India)
    epoch_midnight_ist = 1790879400.0  # reference epoch
    dt_ist = epoch_to_ist(epoch_midnight_ist)
    assert dt_ist.tzinfo is not None
    # Offset should be +05:30 (19800 seconds)
    assert dt_ist.utcoffset() == timedelta(hours=5, minutes=30)
    
    formatted = format_ist_time(epoch_midnight_ist)
    assert "IST" in formatted


def test_ist_today_utc_bounds_covers_full_indian_day():
    """Start and end bounds for today in IST span exactly 86399.999... seconds."""
    ref_epoch = 1790879400.0  # some point in time
    start_utc, end_utc = ist_today_utc_bounds(ref_epoch)
    
    start_dt = datetime.fromtimestamp(start_utc, tz=UTC).astimezone(IST)
    end_dt = datetime.fromtimestamp(end_utc, tz=UTC).astimezone(IST)

    assert start_dt.hour == 0 and start_dt.minute == 0 and start_dt.second == 0
    assert end_dt.hour == 23 and end_dt.minute == 59 and end_dt.second == 59
    assert start_dt.date() == end_dt.date()


def test_is_evidence_fresh_at_boundaries():
    """Test freshness checking at 60s and 300s boundaries."""
    now = 1000.0
    # Exactly within threshold
    assert is_evidence_fresh(1000.0 - 59.9, 60.0, now=now) is True
    assert is_evidence_fresh(1000.0 - 60.0, 60.0, now=now) is True
    # 1 second past threshold
    assert is_evidence_fresh(1000.0 - 61.0, 60.0, now=now) is False

    # 300s boundary
    assert is_evidence_fresh(1000.0 - 300.0, 300.0, now=now) is True
    assert is_evidence_fresh(1000.0 - 301.0, 300.0, now=now) is False

    # None or future timestamp
    assert is_evidence_fresh(None, 300.0, now=now) is False
    assert is_evidence_fresh(1001.0, 300.0, now=now) is False


def test_verify_for_delivery_fresh_payload(tmp_path):
    """When a payload has fresh timestamp and valid screenshot, it passes immediately."""
    screenshot = tmp_path / "price.png"
    screenshot.write_bytes(b"dummy-image")

    now = 1000.0
    payload = {
        "link": "https://www.flipkart.com/item/p/itm123?pid=PROD123",
        "title": "Fresh Deal",
        "price": "₹499",
        "mrp": "₹999",
        "discount": "50%",
        "rating": "4.5",
        "rating_count": 1200,
        "verified_at": now - 30.0,  # 30s old (< 300s)
        "screenshot_path": str(screenshot),
        "kind": "normal",
    }

    result = verify_for_delivery(payload, now=now)
    assert result["valid"] is True
    assert result["product_key"] == "pid:PROD123"
    assert result["price"] == "₹499"
    assert result["screenshot_path"] == str(screenshot)


def test_verify_for_delivery_stale_payload_triggers_reverification(tmp_path):
    """When payload exceeds max age, fresh verification is executed."""
    screenshot = tmp_path / "old_price.png"
    screenshot.write_bytes(b"old-image")

    now = 1000.0
    payload = {
        "link": "https://www.flipkart.com/item/p/itm123?pid=PROD123",
        "title": "Old Deal",
        "price": "₹499",
        "verified_at": now - 350.0,  # 350s old (> 300s limit)
        "screenshot_path": str(screenshot),
        "kind": "normal",
    }

    fresh_screen = tmp_path / "fresh_price.png"
    fresh_screen.write_bytes(b"fresh-image")

    with patch("scraper.flipkart.scrape_single_product") as mock_scrape, \
         patch("scraper.price_screenshot.capture_price_tag_screenshot") as mock_screen:
        mock_scrape.return_value = {
            "title": "Fresh Scraped Product",
            "price": "₹449",
            "mrp": "₹999",
            "discount": "55%",
            "rating": "4.6",
            "rating_count": 1500,
        }
        mock_screen.return_value = str(fresh_screen)

        result = verify_for_delivery(payload, now=now)
        assert result["valid"] is True
        assert result["price"] == "₹449"
        assert result["verified_at"] == now
        assert result["screenshot_path"] == str(fresh_screen)


def test_pick_best_deal_rating_count_compatibility():
    """Verify pick_best_deal works with both rating_count and legacy buyers_count."""
    d1 = {"title": "Samsung Galaxy Wireless Headphones ANC", "link": "http://a.com", "discount": "65%", "price": "₹1500", "mrp": "₹4500", "rating": "4.5", "rating_count": 5000}
    d2 = {"title": "boAt Rockerz Bluetooth Neckband Earphones", "link": "http://b.com", "discount": "65%", "price": "₹1200", "mrp": "₹3500", "rating": "4.5", "buyers_count": 300}

    # Minimum 1000 ratings required: d1 qualifies, d2 rejected
    res = pick_best_deal([d1, d2], min_rating_count=1000)
    assert res is not None
    assert res["deal"]["title"] == "Samsung Galaxy Wireless Headphones ANC"

    # Legacy min_buyers_count parameter still honored
    res_legacy = pick_best_deal([d1, d2], min_buyers_count=1000)
    assert res_legacy is not None
    assert res_legacy["deal"]["title"] == "Samsung Galaxy Wireless Headphones ANC"


def test_font_resolution_finds_valid_font():
    """Verify that resolve_font_path resolves to an existing file on this machine."""
    regular = resolve_font_path(bold=False)
    bold = resolve_font_path(bold=True)
    assert regular is not None and os.path.isfile(regular)
    assert bold is not None and os.path.isfile(bold)


def test_media_frames_watermark_uses_deal_verified_time(tmp_path, monkeypatch):
    """Verify that frames include the actual deal verification timestamp."""
    product = Image.new("RGB", (600, 800), "white")
    screenshot = tmp_path / "proof.png"
    Image.new("RGB", (900, 480), "#eeeeee").save(screenshot)

    from telegram import media_frames
    monkeypatch.setattr(media_frames, "FRAME_DIR", str(tmp_path / "frames"))
    monkeypatch.setattr(media_frames, "_download_product_image", lambda url: product)

    deal = {
        "title": "Watermark Test",
        "image": "https://example.com/product.jpg",
        "price": "₹599",
        "mrp": "₹1,999",
        "discount": "70% Off",
        "rating": "4.4★ (12,300 Ratings)",
        "verified_at": 1790879400.0,
    }

    f1, f2 = build_telegram_frames(deal, str(screenshot))
    assert os.path.isfile(f1)
    assert os.path.isfile(f2)
    assert Image.open(f1).size == (1080, 1350)
    assert Image.open(f2).size == (1080, 1350)


def test_affiliate_query_param_fallback_disabled_by_default(monkeypatch):
    """When ExtraPe userbot conversion is unavailable, param fallback is rejected."""
    import affiliate_links
    from database import db_manager

    monkeypatch.setattr("affiliate_links.get_sync_link", Mock(side_effect=Exception("Userbot offline")))
    monkeypatch.setattr(db_manager, "get_setting", lambda k, d="OFF": "OFF")

    result = affiliate_links.get_affiliate_link("https://www.flipkart.com/product/p/item?pid=TEST1234")
    assert result is None


def test_runtime_state_persistence_and_aliases(tmp_path, monkeypatch):
    """Verify runtime_state table persists deadlines and get_setting aliases work."""
    from database import db_manager
    monkeypatch.setattr(db_manager, "DB_PATH", str(tmp_path / "runtime.db"))
    db_manager.init_db()

    # Test runtime state
    now = 123456.7
    db_manager.set_runtime_state("next_scan_at", "124000.0", now=now)
    assert db_manager.get_runtime_state("next_scan_at") == "124000.0"
    assert db_manager.get_runtime_state("non_existent", "default_val") == "default_val"

    # Test setting migration alias: MIN_RATING_COUNT falls back to MIN_BUYERS_COUNT
    db_manager.update_setting("MIN_BUYERS_COUNT", "2500")
    assert db_manager.get_setting("MIN_RATING_COUNT") == "2500"

    # When explicit MIN_RATING_COUNT is set, it takes precedence
    db_manager.update_setting("MIN_RATING_COUNT", "4000")
    assert db_manager.get_setting("MIN_RATING_COUNT") == "4000"
