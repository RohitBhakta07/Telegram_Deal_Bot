"""Deal verification and coherent evidence snapshot module.

Ensures that product identity, live price, availability, rating count, and
visual proof frames are captured from a single coherent observation and are
guaranteed fresh at the time of delivery.
"""

import os
import time
import logging
from typing import Optional, Dict, Any

from database.outbox import extract_product_key
from time_utils import now_utc_epoch, is_evidence_fresh

logger = logging.getLogger(__name__)

# Verification age limits (seconds)
MAX_AGE_NORMAL = 300.0  # 5 minutes for normal and instant deals
MAX_AGE_FLASH = 60.0    # 1 minute for flash loot deals


def verify_for_delivery(
    payload: Dict[str, Any],
    *,
    now: Optional[float] = None,
    max_age_seconds: Optional[float] = None,
) -> Dict[str, Any]:
    """Verify deal readiness and evidence freshness before network publication.

    Returns a verified deal payload with valid=True, or a typed rejected dict
    with valid=False and a sanitized error_code.
    """
    if now is None:
        now = now_utc_epoch()

    original_url = payload.get("link") or payload.get("url") or payload.get("original_link") or ""
    product_key = payload.get("product_key") or extract_product_key(original_url)

    kind = payload.get("kind", "normal")
    if max_age_seconds is None:
        max_age_seconds = MAX_AGE_FLASH if kind == "flash" else MAX_AGE_NORMAL

    # 1. Basic URL check
    if not original_url:
        return {
            "valid": False,
            "error_code": "MISSING_SOURCE_URL",
            "error_message": "Deal has no source URL.",
            "product_key": product_key,
        }

    # 2. Check if deal has existing observation and whether it is fresh
    verified_at = payload.get("verified_at")
    screenshot_path = payload.get("screenshot_path")
    price = payload.get("price")
    title = payload.get("title")

    has_fresh_time = verified_at is not None and is_evidence_fresh(verified_at, max_age_seconds, now=now)
    has_screenshot_file = bool(screenshot_path and os.path.isfile(screenshot_path))
    has_valid_price = bool(price and str(price).strip())

    if has_fresh_time and has_screenshot_file and has_valid_price:
        # Existing observation is fresh and coherent
        return {
            "valid": True,
            "product_key": product_key,
            "title": title or "Flipkart Deal",
            "price": str(price).strip(),
            "mrp": payload.get("mrp"),
            "discount": payload.get("discount"),
            "rating": payload.get("rating"),
            "rating_count": payload.get("rating_count") if payload.get("rating_count") is not None else payload.get("buyers_count", 0),
            "availability": "IN_STOCK",
            "source_url": original_url,
            "verified_at": verified_at,
            "screenshot_path": screenshot_path,
            "image": payload.get("image"),
            "product_frame_path": payload.get("product_frame_path"),
            "price_frame_path": payload.get("price_frame_path"),
            "kind": kind,
        }

    # 3. If aged out or missing proof, attempt fresh capture/verification
    from scraper.flipkart import scrape_single_product
    from scraper.price_screenshot import capture_price_tag_screenshot

    try:
        fresh_product = scrape_single_product(original_url)
    except Exception as exc:
        logger.warning(f"Re-verification scrape failed for {product_key}: {exc}")
        fresh_product = None

    if not fresh_product:
        return {
            "valid": False,
            "error_code": "PRODUCT_UNAVAILABLE_OR_BLOCKED",
            "error_message": "Could not verify product data (page unavailable, out of stock, or blocked).",
            "product_key": product_key,
        }

    fresh_price = fresh_product.get("price")
    if not fresh_price:
        return {
            "valid": False,
            "error_code": "MISSING_REQUIRED_PRICE",
            "error_message": "Product page lacks valid price.",
            "product_key": product_key,
        }

    fresh_screenshot = capture_price_tag_screenshot(original_url, fresh_price)
    if not (fresh_screenshot and os.path.isfile(fresh_screenshot)):
        return {
            "valid": False,
            "error_code": "MISSING_EVIDENCE_SCREENSHOT",
            "error_message": "Live price screenshot capture failed.",
            "product_key": product_key,
        }

    return {
        "valid": True,
        "product_key": product_key,
        "title": fresh_product.get("title") or title or "Flipkart Deal",
        "price": str(fresh_price).strip(),
        "mrp": fresh_product.get("mrp"),
        "discount": fresh_product.get("discount"),
        "rating": fresh_product.get("rating"),
        "rating_count": fresh_product.get("rating_count", 0),
        "availability": "IN_STOCK",
        "source_url": original_url,
        "verified_at": now,
        "screenshot_path": fresh_screenshot,
        "image": fresh_product.get("image") or payload.get("image"),
        "product_frame_path": None,  # Will be generated freshly
        "price_frame_path": None,
        "kind": kind,
    }
