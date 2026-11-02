"""Trend provider separation: raw trend fetching, smart caching, rate-limit cooldowns, and status attribution."""

from __future__ import annotations

import logging
import random
import threading
import time
import urllib.parse
from typing import List, Optional

from analyzer.search_models import TrendSnapshot

logger = logging.getLogger(__name__)

# ==========================================
# 🧠 SMART CACHING & TIMING CONFIGURATION
# ==========================================
CACHE_DURATION = 6 * 60 * 60        # 6 hours normal cache
COOLDOWN_AFTER_429 = 2 * 60 * 60    # 2 hours cooldown after 429 rate limit
COOLDOWN_AFTER_ERROR = 15 * 60      # 15 minutes cooldown after timeout / connection error
EMPTY_CACHE_DURATION = 30 * 60      # 30 minutes cache for empty trends responses

_cached_snapshot: Optional[TrendSnapshot] = None
_rate_limited_until: float = 0.0
_trends_lock = threading.Lock()


def clear_trend_cache_for_testing():
    """Reset global trend cache and cooldown state (for deterministic tests)."""
    global _cached_snapshot, _rate_limited_until
    with _trends_lock:
        _cached_snapshot = None
        _rate_limited_until = 0.0


def fetch_trends(
    now: Optional[float] = None,
    pytrend_client: Any = None,
) -> TrendSnapshot:
    """Fetch raw market trends with caching, cooldowns, and accurate status attribution.

    Returns TrendSnapshot with:
      status: 'live' | 'cached' | 'unavailable'
      source: 'google_trends'
      phrases: list[str]
      fetched_at, expires_at: timestamps
      error: sanitized error description if failed

    NEVER returns random configured keywords disguised as live trends.
    """
    global _cached_snapshot, _rate_limited_until

    if now is None:
        now = time.time()

    with _trends_lock:
        # 1. Check rate limit / error cooldown
        if now < _rate_limited_until:
            if _cached_snapshot and now < _cached_snapshot.expires_at:
                logger.info("Trends: Cooling down, serving unexpired cached trends.")
                return TrendSnapshot(
                    phrases=list(_cached_snapshot.phrases),
                    source=_cached_snapshot.source,
                    fetched_at=_cached_snapshot.fetched_at,
                    expires_at=_cached_snapshot.expires_at,
                    status="cached",
                    error="Serving cached trends during cooldown",
                )
            logger.warning("Trends: Provider cooling down and no unexpired cache available.")
            return TrendSnapshot(
                phrases=[],
                source="google_trends",
                fetched_at=now,
                expires_at=now + 300.0,
                status="unavailable",
                error="Google Trends in cooldown period (rate limited or connection error)",
            )

        # 2. Check active unexpired cache
        if _cached_snapshot and now < _cached_snapshot.expires_at:
            logger.info("Trends: Serving unexpired cached trends.")
            return TrendSnapshot(
                phrases=list(_cached_snapshot.phrases),
                source=_cached_snapshot.source,
                fetched_at=_cached_snapshot.fetched_at,
                expires_at=_cached_snapshot.expires_at,
                status="cached",
            )

    # 3. Live fetch from provider
    logger.info("Trends: Fetching LIVE market trends from Google Trends...")
    try:
        raw_phrases = []

        if pytrend_client is not None:
            # Injected mock or custom client
            pytrend = pytrend_client
        else:
            from pytrends.request import TrendReq
            custom_header = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/122.0.0.0 Safari/537.36"
                )
            }
            pytrend = TrendReq(
                hl="en-IN",
                tz=330,
                timeout=(10, 25),
                requests_args={"headers": custom_header},
            )

        pytrend.build_payload(["flipkart"], geo="IN", timeframe="now 1-d")
        related_data = pytrend.related_queries()

        if related_data and "flipkart" in related_data and related_data["flipkart"].get("rising") is not None:
            rising_df = related_data["flipkart"]["rising"]
            if hasattr(rising_df, "get") and rising_df.get("query") is not None:
                trends = rising_df["query"].tolist()
            elif hasattr(rising_df, "__getitem__"):
                trends = rising_df["query"].tolist()
            else:
                trends = []

            for t in trends[:20]:
                clean_trend = str(t).replace("flipkart", "").strip().lower()
                if len(clean_trend) > 2 and clean_trend not in raw_phrases:
                    raw_phrases.append(clean_trend)

        with _trends_lock:
            # Cache duration: normal if phrases found, shorter if empty
            duration = CACHE_DURATION if raw_phrases else EMPTY_CACHE_DURATION
            snapshot = TrendSnapshot(
                phrases=raw_phrases,
                source="google_trends",
                fetched_at=now,
                expires_at=now + duration,
                status="live",
                error=None,
            )
            _cached_snapshot = snapshot
            return snapshot

    except Exception as e:
        err_str = str(e)
        logger.warning(f"Trends API error: {err_str}")

        is_429 = "429" in err_str or "too many requests" in err_str.lower()
        cooldown_time = COOLDOWN_AFTER_429 if is_429 else COOLDOWN_AFTER_ERROR

        with _trends_lock:
            _rate_limited_until = now + cooldown_time

            # If previous cache exists and not ancient, return it with cached status
            if _cached_snapshot and now < _cached_snapshot.expires_at:
                return TrendSnapshot(
                    phrases=list(_cached_snapshot.phrases),
                    source=_cached_snapshot.source,
                    fetched_at=_cached_snapshot.fetched_at,
                    expires_at=_cached_snapshot.expires_at,
                    status="cached",
                    error=f"Provider error ({err_str}), falling back to cache",
                )

            err_msg = f"Google Trends rate limited (429): {err_str}" if is_429 else f"Google Trends fetch failed: {err_str}"
            return TrendSnapshot(
                phrases=[],
                source="google_trends",
                fetched_at=now,
                expires_at=now + 300.0,
                status="unavailable",
                error=err_msg,
            )


def build_flipkart_url(keyword: str, min_discount: int = 60, page: int = 1) -> str:
    """Build Flipkart search URL with keyword, discount filter, and pagination."""
    encoded_keyword = urllib.parse.quote_plus(keyword)
    return (
        f"https://www.flipkart.com/search?q={encoded_keyword}"
        f"&p%5B%5D=facets.discount_range_v1%255B%255D%3D{min_discount}%2525%2Bmore&page={page}"
    )


def get_current_trend(vip_products_list: List[str]) -> str:
    """Legacy compatibility helper. Returns matched live trend or fallback."""
    snapshot = fetch_trends()
    if snapshot.status != "unavailable" and snapshot.phrases:
        for phrase in snapshot.phrases:
            for vip in vip_products_list:
                if vip.lower() in phrase:
                    return vip
    # Fallback to random if no trend matched
    return random.choice(vip_products_list) if vip_products_list else ""
