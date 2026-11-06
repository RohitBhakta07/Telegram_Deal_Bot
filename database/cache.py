"""Authoritative In-Memory Fast Cache for Telegram Deal Hunter Bot.

Provides thread-safe, sub-millisecond local caching for:
1. Scraping Deduplication: 30-day delivery receipts mapping product_key -> Set[channel_id].
   Resolves duplicate checks (is_delivered) in <0.05ms without remote database roundtrips.
2. Categories: Full category tree cached in-memory with instant write-through invalidation.
3. Settings: Runtime configurations with instant invalidation and optional TTL support.
"""

from __future__ import annotations

import copy
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Set, Union


class DeduplicationCache:
    """Thread-safe in-memory cache for delivery receipts deduplication."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._receipts: Dict[str, Set[str]] = {}

    def prime(self, receipt_map: Dict[str, Iterable[Union[str, int]]]) -> None:
        """Preload delivery receipt map (product_key -> set of channel_ids)."""
        with self._lock:
            self._receipts.clear()
            for key, channels in receipt_map.items():
                str_key = str(key)
                self._receipts[str_key] = {str(ch) for ch in channels}

    def is_delivered(self, product_key: str, channel_id: Union[str, int]) -> bool:
        """Return True if product was already delivered to channel, False otherwise (O(1))."""
        str_key = str(product_key)
        str_channel = str(channel_id)
        with self._lock:
            channel_set = self._receipts.get(str_key)
            if channel_set is None:
                return False
            return str_channel in channel_set

    def record(self, product_key: str, channel_id: Union[str, int]) -> None:
        """Record delivery of product to channel in memory immediately."""
        str_key = str(product_key)
        str_channel = str(channel_id)
        with self._lock:
            if str_key not in self._receipts:
                self._receipts[str_key] = {str_channel}
            else:
                self._receipts[str_key].add(str_channel)

    def clear(self) -> None:
        """Clear all deduplication records."""
        with self._lock:
            self._receipts.clear()


class CategoryCache:
    """Thread-safe in-memory cache for categories with write-through invalidation."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._categories: Optional[List[Dict[str, Any]]] = None

    def get(self) -> Optional[List[Dict[str, Any]]]:
        """Return a defensive deep copy of cached categories, or None if uncached."""
        with self._lock:
            if self._categories is None:
                return None
            return copy.deepcopy(self._categories)

    def set(self, categories: List[Dict[str, Any]]) -> None:
        """Store categories in cache."""
        with self._lock:
            self._categories = copy.deepcopy(categories)

    def invalidate(self) -> None:
        """Invalidate cached categories immediately."""
        with self._lock:
            self._categories = None

    def clear(self) -> None:
        """Clear category cache."""
        self.invalidate()


class SettingsCache:
    """Thread-safe key-value cache with optional TTL."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        # key -> (value, expiry_monotonic_timestamp)
        self._settings: Dict[str, tuple[Any, Optional[float]]] = {}

    def get(self, key: str, default: Any = None) -> Any:
        """Get cached setting value, returning default if missing or expired."""
        with self._lock:
            entry = self._settings.get(key)
            if entry is None:
                return default
            val, expiry = entry
            if expiry is not None and time.monotonic() > expiry:
                del self._settings[key]
                return default
            return val

    def set(self, key: str, value: Any, ttl: Optional[float] = None) -> None:
        """Set cached setting value with optional TTL in seconds."""
        expiry = (time.monotonic() + ttl) if ttl is not None else None
        with self._lock:
            self._settings[key] = (value, expiry)

    def invalidate(self, key: Optional[str] = None) -> None:
        """Invalidate specific setting or all settings if key is None."""
        with self._lock:
            if key is None:
                self._settings.clear()
            else:
                self._settings.pop(key, None)

    def clear(self) -> None:
        """Clear settings cache."""
        with self._lock:
            self._settings.clear()


class FastCache:
    """Unified authoritative in-memory fast cache."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._dedup = DeduplicationCache()
        self._cat_cache = CategoryCache()
        self._settings_cache = SettingsCache()

    # --- Deduplication Interface ---

    def prime_deduplication(self, receipt_map: Dict[str, Iterable[Union[str, int]]]) -> None:
        """Prime deduplication cache with 30-day delivery receipts."""
        self._dedup.prime(receipt_map)

    def is_delivered(self, product_key: str, channel_id: Union[str, int]) -> bool:
        """Check if product has been delivered to channel in <0.05ms without network calls."""
        return self._dedup.is_delivered(product_key, channel_id)

    def record_delivery(self, product_key: str, channel_id: Union[str, int]) -> None:
        """Record delivery of product to channel in memory immediately."""
        self._dedup.record(product_key, channel_id)

    # --- Categories Interface ---

    def set_categories(self, categories: List[Dict[str, Any]]) -> None:
        """Cache categories."""
        self._cat_cache.set(categories)

    def get_categories(self) -> Optional[List[Dict[str, Any]]]:
        """Get cached categories (or None if uncached)."""
        return self._cat_cache.get()

    def invalidate_categories(self) -> None:
        """Invalidate cached categories."""
        self._cat_cache.invalidate()

    @property
    def categories(self) -> Optional[List[Dict[str, Any]]]:
        """Convenience property for accessing cached categories."""
        return self.get_categories()

    # --- Settings Interface ---

    def get_setting(self, key: str, default: Any = None) -> Any:
        """Get cached setting value."""
        return self._settings_cache.get(key, default)

    def set_setting(self, key: str, value: Any, ttl: Optional[float] = None) -> None:
        """Cache setting value with optional TTL."""
        self._settings_cache.set(key, value, ttl)

    def invalidate_setting(self, key: Optional[str] = None) -> None:
        """Invalidate specific setting or all settings if key is None."""
        self._settings_cache.invalidate(key)

    # --- Isolation Interface ---

    def reset(self) -> None:
        """Reset all cache structures for clean test isolation."""
        with self._lock:
            self._dedup.clear()
            self._cat_cache.clear()
            self._settings_cache.clear()


# ==============================================================================
# Module-Level Singleton & Factory Helpers
# ==============================================================================

_GLOBAL_FAST_CACHE: Optional[FastCache] = None
_GLOBAL_LOCK = threading.RLock()


def get_fast_cache() -> FastCache:
    """Retrieve the application-wide singleton FastCache instance."""
    global _GLOBAL_FAST_CACHE
    with _GLOBAL_LOCK:
        if _GLOBAL_FAST_CACHE is None:
            _GLOBAL_FAST_CACHE = FastCache()
        return _GLOBAL_FAST_CACHE


def init_fast_cache() -> FastCache:
    """Initialize or reset and return the singleton FastCache."""
    global _GLOBAL_FAST_CACHE
    with _GLOBAL_LOCK:
        if _GLOBAL_FAST_CACHE is None:
            _GLOBAL_FAST_CACHE = FastCache()
        else:
            _GLOBAL_FAST_CACHE.reset()
        return _GLOBAL_FAST_CACHE


def reset_fast_cache() -> None:
    """Reset the singleton FastCache instance for clean test execution."""
    global _GLOBAL_FAST_CACHE
    with _GLOBAL_LOCK:
        if _GLOBAL_FAST_CACHE is not None:
            _GLOBAL_FAST_CACHE.reset()
