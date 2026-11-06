"""Unit tests for database/cache.py (Authoritative In-Memory Fast Cache).

Covers:
- Deduplication caching (prime_deduplication, is_delivered, record_delivery)
- Sub-millisecond latency (< 0.05ms per lookup)
- Category caching and write-through invalidation
- Settings caching with optional TTL
- Test isolation via reset()
- Singleton management (get_fast_cache, init_fast_cache, reset_fast_cache)
- Component classes (CategoryCache, DeduplicationCache, SettingsCache)
- Thread-safety under high concurrency
"""

import time
import threading
from concurrent.futures import ThreadPoolExecutor
import pytest

from database.cache import (
    FastCache,
    CategoryCache,
    DeduplicationCache,
    SettingsCache,
    get_fast_cache,
    init_fast_cache,
    reset_fast_cache,
)


class TestFastCacheDeduplication:
    """Test deduplication caching logic and performance."""

    def test_deduplication_prime_and_lookup(self):
        """Verify prime_deduplication preloads 30-day receipt mappings and evaluates hits/misses."""
        cache = FastCache()
        cache.reset()

        cache.prime_deduplication({
            "p1": {"c1"},
            "p2": ["c1", "c2"],
        })

        assert cache.is_delivered("p1", "c1") is True
        assert cache.is_delivered("p1", "c2") is False
        assert cache.is_delivered("p999", "c1") is False
        assert cache.is_delivered("p2", "c1") is True
        assert cache.is_delivered("p2", "c2") is True
        assert cache.is_delivered("p2", "c3") is False

    def test_record_delivery_updates_immediately(self):
        """Verify record_delivery updates the in-memory receipt map instantly."""
        cache = FastCache()
        cache.reset()

        assert cache.is_delivered("prod_abc", "chan_100") is False

        # First delivery to existing product or new product
        cache.record_delivery("prod_abc", "chan_100")
        assert cache.is_delivered("prod_abc", "chan_100") is True
        assert cache.is_delivered("prod_abc", "chan_200") is False

        # Second delivery to same product different channel
        cache.record_delivery("prod_abc", "chan_200")
        assert cache.is_delivered("prod_abc", "chan_100") is True
        assert cache.is_delivered("prod_abc", "chan_200") is True

    def test_channel_id_type_normalization(self):
        """Verify integer channel IDs (e.g. -100123) and string representations normalize cleanly."""
        cache = FastCache()
        cache.reset()

        cache.record_delivery("prod_xyz", -100123456789)
        assert cache.is_delivered("prod_xyz", "-100123456789") is True
        assert cache.is_delivered("prod_xyz", -100123456789) is True

    def test_submillisecond_deduplication_latency(self):
        """Verify 1,000 lookups against 5,000 cached products average < 0.05ms per check."""
        cache = FastCache()
        cache.reset()

        # Prime with 5,000 products, each delivered to 3 channels
        dataset = {f"item_{i}": {f"ch_{j}" for j in range(3)} for i in range(5000)}
        cache.prime_deduplication(dataset)

        # Measure 1,000 lookups
        start = time.perf_counter()
        for i in range(1000):
            res = cache.is_delivered(f"item_{i}", "ch_1")
            assert res is True
        elapsed_sec = time.perf_counter() - start

        avg_latency_ms = (elapsed_sec / 1000.0) * 1000.0
        assert avg_latency_ms < 0.05, f"Expected < 0.05ms, got {avg_latency_ms:.5f}ms"


class TestFastCacheCategories:
    """Test category caching and instant invalidation."""

    def test_set_and_get_categories(self):
        """Verify setting categories and reading them returns a copy to prevent mutation."""
        cache = FastCache()
        cache.reset()

        assert cache.get_categories() is None
        assert cache.categories is None

        sample_cats = [
            {"id": 1, "name": "Laptops", "priority": "HIGH"},
            {"id": 2, "name": "Smartphones", "priority": "MEDIUM"},
        ]
        cache.set_categories(sample_cats)

        cats = cache.get_categories()
        assert len(cats) == 2
        assert cats[0]["name"] == "Laptops"
        assert cache.categories == cats

        # Defensive copy test
        cats.append({"id": 3, "name": "Audio"})
        assert len(cache.get_categories()) == 2

    def test_invalidate_categories(self):
        """Verify invalidating categories resets cached categories to None immediately."""
        cache = FastCache()
        cache.reset()

        cache.set_categories([{"id": 1, "name": "Electronics"}])
        assert cache.get_categories() is not None

        cache.invalidate_categories()
        assert cache.get_categories() is None
        assert cache.categories is None


class TestFastCacheSettings:
    """Test settings caching with write-through and optional TTL."""

    def test_get_and_set_setting(self):
        """Verify basic key-value settings storage and retrieval with default fallback."""
        cache = FastCache()
        cache.reset()

        assert cache.get_setting("non_existent", "default_val") == "default_val"
        assert cache.get_setting("non_existent") is None

        cache.set_setting("app_mode", "production")
        assert cache.get_setting("app_mode") == "production"

        cache.set_setting("batch_size", 50)
        assert cache.get_setting("batch_size") == 50

    def test_invalidate_setting(self):
        """Verify single setting invalidation and blanket invalidation."""
        cache = FastCache()
        cache.reset()

        cache.set_setting("k1", "v1")
        cache.set_setting("k2", "v2")

        cache.invalidate_setting("k1")
        assert cache.get_setting("k1") is None
        assert cache.get_setting("k2") == "v2"

        # Invalidate all settings
        cache.invalidate_setting()
        assert cache.get_setting("k2") is None

    def test_setting_ttl_expiration(self):
        """Verify setting configured with TTL expires automatically after elapsed duration."""
        cache = FastCache()
        cache.reset()

        cache.set_setting("ephemeral_token", "abc123xyz", ttl=0.05)
        assert cache.get_setting("ephemeral_token") == "abc123xyz"

        time.sleep(0.08)
        assert cache.get_setting("ephemeral_token") is None
        assert cache.get_setting("ephemeral_token", "fallback") == "fallback"


class TestFastCacheResetAndSingletons:
    """Test reset isolation and module-level singleton helpers."""

    def test_reset_clears_all_structures(self):
        """Verify reset() empties deduplication receipts, categories, and settings."""
        cache = FastCache()
        cache.prime_deduplication({"p1": {"c1"}})
        cache.set_categories([{"id": 1}])
        cache.set_setting("s1", "v1")

        cache.reset()

        assert cache.is_delivered("p1", "c1") is False
        assert cache.get_categories() is None
        assert cache.categories is None
        assert cache.get_setting("s1") is None

    def test_singleton_helpers(self):
        """Verify get_fast_cache(), init_fast_cache(), and reset_fast_cache()."""
        reset_fast_cache()
        c1 = get_fast_cache()
        c2 = get_fast_cache()
        assert c1 is c2

        c1.set_setting("singleton_key", "singleton_val")
        assert c2.get_setting("singleton_key") == "singleton_val"

        reset_fast_cache()
        assert c1.get_setting("singleton_key") is None

        c3 = init_fast_cache()
        assert c3 is not None
        assert isinstance(c3, FastCache)


class TestFastCacheComponents:
    """Test individual sub-component cache classes."""

    def test_deduplication_cache_component(self):
        dedup = DeduplicationCache()
        dedup.prime({"k1": {"ch1"}})
        assert dedup.is_delivered("k1", "ch1") is True
        assert dedup.is_delivered("k1", "ch2") is False
        dedup.record("k1", "ch2")
        assert dedup.is_delivered("k1", "ch2") is True
        dedup.clear()
        assert dedup.is_delivered("k1", "ch1") is False

    def test_category_cache_component(self):
        cat_cache = CategoryCache()
        assert cat_cache.get() is None
        cat_cache.set([{"id": 10}])
        assert len(cat_cache.get()) == 1
        cat_cache.invalidate()
        assert cat_cache.get() is None

    def test_settings_cache_component(self):
        s_cache = SettingsCache()
        assert s_cache.get("theme", "dark") == "dark"
        s_cache.set("theme", "light")
        assert s_cache.get("theme") == "light"
        s_cache.invalidate("theme")
        assert s_cache.get("theme") is None


class TestFastCacheThreadSafety:
    """Test thread-safety under heavy concurrent reads and writes."""

    def test_concurrent_deduplication_reads_and_writes(self):
        """Verify multi-threaded writes to same and distinct keys avoid race conditions or corruption."""
        cache = FastCache()
        cache.reset()

        num_threads = 10
        records_per_thread = 50

        def worker_task(thread_id: int):
            for i in range(records_per_thread):
                prod_key = f"thread_prod_{i % 10}"
                chan_id = f"chan_{thread_id}_{i}"
                cache.record_delivery(prod_key, chan_id)
                assert cache.is_delivered(prod_key, chan_id) is True

        with ThreadPoolExecutor(max_workers=num_threads) as executor:
            futures = [executor.submit(worker_task, tid) for tid in range(num_threads)]
            for f in futures:
                f.result()

        # Check total recorded deliveries across all threads
        for i in range(10):
            prod_key = f"thread_prod_{i}"
            # Each product (i % 10 == i) should have been hit 5 times per thread = 5 * 10 = 50 deliveries
            # Check a few
            assert cache.is_delivered(prod_key, f"chan_0_{i}") is True
            assert cache.is_delivered(prod_key, f"chan_9_{i + 40}") is True

    def test_concurrent_settings_and_categories(self):
        """Verify simultaneous settings mutations, category updates, and invalidations across threads."""
        cache = FastCache()
        cache.reset()

        stop_event = threading.Event()

        def category_writer():
            step = 0
            while not stop_event.is_set():
                cache.set_categories([{"id": step, "name": f"Cat_{step}"}])
                if step % 3 == 0:
                    cache.invalidate_categories()
                step += 1

        def category_reader():
            while not stop_event.is_set():
                cats = cache.get_categories()
                if cats is not None:
                    assert isinstance(cats, list)

        def settings_worker(tid: int):
            for i in range(100):
                cache.set_setting(f"worker_{tid}_key", f"val_{i}")
                assert cache.get_setting(f"worker_{tid}_key") == f"val_{i}"
                if i % 10 == 0:
                    cache.invalidate_setting(f"worker_{tid}_key")

        threads = [
            threading.Thread(target=category_writer),
            threading.Thread(target=category_reader),
        ]
        for tid in range(5):
            threads.append(threading.Thread(target=settings_worker, args=(tid,)))

        for t in threads:
            t.start()

        time.sleep(0.2)
        stop_event.set()

        for t in threads:
            t.join(timeout=2.0)
            assert not t.is_alive(), "Thread did not terminate cleanly (deadlock?)"
