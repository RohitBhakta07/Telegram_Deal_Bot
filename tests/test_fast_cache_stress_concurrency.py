"""Empirical adversarial stress test harness for FastCache concurrency and reset.

Specifically tests:
1. 50 concurrent threads simultaneously reading `is_delivered()`, writing `record_delivery()`,
   invalidating categories, and setting/getting settings. Ensures zero exceptions, race conditions,
   or memory corruption.
2. `reset()` executed under heavy active multi-threaded load, verifying that all internal
   maps and sets are emptied and reinitialized cleanly.
3. Settings TTL expiration: verifies that expired settings return default/None, negative and zero
   TTLs expire immediately, and internal dictionary is purged without race conditions.
"""

from __future__ import annotations

import random
import threading
import time
from typing import Any, List

import pytest

from database.cache import (
    CategoryCache,
    DeduplicationCache,
    FastCache,
    SettingsCache,
    get_fast_cache,
    init_fast_cache,
    reset_fast_cache,
)


class TestConcurrency50Threads:
    """Stress test FastCache with 50 concurrent threads performing mixed operations."""

    def test_50_concurrent_threads_simultaneous_operations(self):
        """50 concurrent threads executing simultaneously:
        - 15 dedup reader threads
        - 15 dedup writer threads
        - 10 category managers (set, get, invalidate)
        - 10 settings managers (set with TTL, set without TTL, get, invalidate)

        Asserts:
        - Zero exceptions across all 50 threads
        - No deadlocks (all threads join within timeout)
        - State consistency post-execution
        """
        cache = FastCache()
        cache.reset()

        # Prime initial data
        initial_map = {
            f"seeded_prod_{i}": {f"chan_{j}" for j in range(5)}
            for i in range(200)
        }
        cache.prime_deduplication(initial_map)
        cache.set_categories([{"id": i, "name": f"Category_{i}"} for i in range(20)])

        stop_event = threading.Event()
        errors: List[str] = []
        errors_lock = threading.Lock()

        def record_error(msg: str):
            with errors_lock:
                errors.append(msg)

        # 1. 15 Dedup Readers
        def dedup_reader(tid: int):
            try:
                while not stop_event.is_set():
                    p_idx = random.randint(0, 199)
                    c_idx = random.randint(0, 4)
                    if not cache.is_delivered(f"seeded_prod_{p_idx}", f"chan_{c_idx}"):
                        record_error(f"Seeded lookup failed for seeded_prod_{p_idx}")
                        break

                    # Random miss check
                    missing_prod = f"missing_{random.randint(10000, 99999)}"
                    if cache.is_delivered(missing_prod, "chan_0"):
                        record_error(f"Unseeded product unexpectedly delivered: {missing_prod}")
                        break
                    time.sleep(0.0001)
            except Exception as e:
                record_error(f"dedup_reader {tid} exception: {e}")

        # 2. 15 Dedup Writers
        written_records: set[tuple[str, str]] = set()
        written_lock = threading.Lock()

        def dedup_writer(tid: int):
            try:
                seq = 0
                while not stop_event.is_set():
                    seq += 1
                    prod = f"dyn_{tid}_{seq % 30}"
                    chan = f"ch_{tid}_{seq}"
                    cache.record_delivery(prod, chan)
                    with written_lock:
                        written_records.add((prod, chan))

                    if not cache.is_delivered(prod, chan):
                        record_error(f"Immediate read-after-write failed: {prod} -> {chan}")
                        break
                    time.sleep(0.0001)
            except Exception as e:
                record_error(f"dedup_writer {tid} exception: {e}")

        # 3. 10 Category Managers
        def category_manager(tid: int):
            try:
                seq = 0
                while not stop_event.is_set():
                    seq += 1
                    action = seq % 4
                    if action == 0:
                        cache.set_categories([{"id": j, "writer": tid, "seq": seq} for j in range(10)])
                    elif action == 1:
                        cache.invalidate_categories()
                    else:
                        cats = cache.get_categories()
                        if cats is not None:
                            # Test defensive copy: mutate locally and ensure internal cache unaffected
                            cats.append({"corrupted": True})
                            fresh = cache.get_categories()
                            if fresh is not None and len(fresh) > 0 and "corrupted" in fresh[-1]:
                                record_error("Category cache corrupted by external list mutation")
                                break
                    time.sleep(0.0002)
            except Exception as e:
                record_error(f"category_manager {tid} exception: {e}")

        # 4. 10 Settings Managers
        def settings_manager(tid: int):
            try:
                seq = 0
                while not stop_event.is_set():
                    seq += 1
                    s_key = f"key_{tid}_{seq % 15}"
                    mode = seq % 4
                    if mode == 0:
                        cache.set_setting(s_key, f"val_{seq}")
                    elif mode == 1:
                        cache.set_setting(s_key, f"ephem_{seq}", ttl=0.02)
                    elif mode == 2:
                        cache.get_setting(s_key, default="fallback")
                    else:
                        cache.invalidate_setting(s_key)
                    time.sleep(0.0001)
            except Exception as e:
                record_error(f"settings_manager {tid} exception: {e}")

        # Create exactly 50 threads
        threads: List[threading.Thread] = []
        for i in range(15):
            threads.append(threading.Thread(target=dedup_reader, args=(i,)))
        for i in range(15):
            threads.append(threading.Thread(target=dedup_writer, args=(i,)))
        for i in range(10):
            threads.append(threading.Thread(target=category_manager, args=(i,)))
        for i in range(10):
            threads.append(threading.Thread(target=settings_manager, args=(i,)))

        assert len(threads) == 50, f"Expected 50 threads, created {len(threads)}"

        for t in threads:
            t.start()

        # Run concurrent load for 2.0 seconds
        time.sleep(2.0)
        stop_event.set()

        for t in threads:
            t.join(timeout=3.0)
            assert not t.is_alive(), "Thread deadlock detected: thread did not terminate"

        assert len(errors) == 0, f"Errors occurred during 50-thread concurrent run: {errors}"

        # Verify recorded deliveries
        with written_lock:
            sample_records = list(written_records)[:300]
            for prod, chan in sample_records:
                assert cache.is_delivered(prod, chan) is True, f"Receipt lost: {prod} -> {chan}"


class TestResetUnderActiveLoad:
    """Stress test reset() behavior while concurrent read/write threads are active."""

    def test_reset_under_50_active_threads(self):
        """Run 50 active worker threads mutating all parts of FastCache.
        Trigger cache.reset() multiple times during active execution.
        Verify that after execution and final reset:
        - Deduplication map is completely empty
        - Category cache is None
        - Settings map is completely empty
        - Reinitialization after reset functions properly
        """
        cache = FastCache()
        cache.reset()

        stop_event = threading.Event()
        errors: List[str] = []
        errors_lock = threading.Lock()

        def worker(tid: int):
            try:
                step = 0
                while not stop_event.is_set():
                    step += 1
                    # Dedup operations
                    k = f"p_{tid}_{step % 10}"
                    c = f"c_{step % 3}"
                    cache.record_delivery(k, c)
                    cache.is_delivered(k, c)

                    # Categories
                    if step % 3 == 0:
                        cache.set_categories([{"k": step}])
                    cache.get_categories()

                    # Settings
                    cache.set_setting(f"s_{tid}", step, ttl=0.05)
                    cache.get_setting(f"s_{tid}", default=-1)

                    time.sleep(0.0001)
            except Exception as e:
                with errors_lock:
                    errors.append(f"Worker {tid} error: {e}")

        # Start 50 active workers
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(50)]
        for t in threads:
            t.start()

        # Trigger reset() multiple times under load
        for _ in range(5):
            time.sleep(0.08)
            cache.reset()

        stop_event.set()
        for t in threads:
            t.join(timeout=3.0)
            assert not t.is_alive(), "Worker hung or deadlocked during reset"

        assert len(errors) == 0, f"Errors occurred during active reset: {errors}"

        # Final reset and verify clean empty state
        cache.reset()

        # Verify DeduplicationCache internal map is empty
        assert cache._dedup._receipts == {}
        assert cache.is_delivered("p_0_0", "c_0") is False

        # Verify CategoryCache internal state is None
        assert cache._cat_cache._categories is None
        assert cache.get_categories() is None
        assert cache.categories is None

        # Verify SettingsCache internal map is empty
        assert cache._settings_cache._settings == {}
        assert cache.get_setting("s_0") is None

        # Verify clean reinitialization and operation post-reset
        cache.record_delivery("new_prod", "new_chan")
        assert cache.is_delivered("new_prod", "new_chan") is True
        cache.set_categories([{"new": "cat"}])
        assert cache.get_categories() == [{"new": "cat"}]
        cache.set_setting("new_key", "new_val")
        assert cache.get_setting("new_key") == "new_val"


class TestSettingsTTLExpirationAdversarial:
    """Stress test Settings TTL expiration semantics and edge cases."""

    def test_settings_ttl_expiration_and_defaults(self):
        """Verify:
        - Expired settings return None or the caller-supplied default.
        - Expired settings are deleted from internal dictionary on access.
        - Non-expired settings return their value.
        - Zero and negative TTL expire immediately.
        - Updating an expired setting restores it.
        """
        cache = FastCache()
        cache.reset()

        # Non-existent key returns default or None
        assert cache.get_setting("unknown_key") is None
        assert cache.get_setting("unknown_key", "fallback") == "fallback"

        # Setting with positive TTL
        cache.set_setting("temp_auth", "token_123", ttl=0.05)
        # Before expiration
        assert cache.get_setting("temp_auth") == "token_123"
        assert cache.get_setting("temp_auth", "fallback") == "token_123"

        # Wait for expiration
        time.sleep(0.07)
        # After expiration, returns None / default
        assert cache.get_setting("temp_auth") is None
        assert cache.get_setting("temp_auth", "fallback") == "fallback"
        # Confirm expired entry is deleted from internal dictionary
        assert "temp_auth" not in cache._settings_cache._settings

        # Zero TTL (expires immediately)
        cache.set_setting("zero_ttl", "val_zero", ttl=0.0)
        time.sleep(0.001)
        assert cache.get_setting("zero_ttl") is None
        assert cache.get_setting("zero_ttl", "default_zero") == "default_zero"
        assert "zero_ttl" not in cache._settings_cache._settings

        # Negative TTL (already expired in the past)
        cache.set_setting("neg_ttl", "val_neg", ttl=-5.0)
        assert cache.get_setting("neg_ttl") is None
        assert cache.get_setting("neg_ttl", "default_neg") == "default_neg"
        assert "neg_ttl" not in cache._settings_cache._settings

        # Re-set an expired key without TTL
        cache.set_setting("temp_auth", "new_permanent_token")
        assert cache.get_setting("temp_auth") == "new_permanent_token"
        time.sleep(0.07)
        assert cache.get_setting("temp_auth") == "new_permanent_token"

    def test_concurrent_ttl_expiration_race(self):
        """20 threads querying a key right at the expiration moment.
        Ensures thread safety when multiple threads encounter the expired key simultaneously
        and attempt `del self._settings[key]`.
        """
        cache = FastCache()
        cache.reset()

        test_key = "race_ttl_key"
        cache.set_setting(test_key, "secret", ttl=0.03)

        observed_values: List[Any] = []
        obs_lock = threading.Lock()

        def reader_task():
            local_obs = []
            for _ in range(60):
                val = cache.get_setting(test_key, default="EXPIRED_SENTINEL")
                local_obs.append(val)
                time.sleep(0.001)
            with obs_lock:
                observed_values.extend(local_obs)

        threads = [threading.Thread(target=reader_task) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # Both valid value and expired sentinel should have been observed
        assert "secret" in observed_values
        assert "EXPIRED_SENTINEL" in observed_values

        # Final state must be fully evicted
        assert cache.get_setting(test_key) is None
        assert test_key not in cache._settings_cache._settings
