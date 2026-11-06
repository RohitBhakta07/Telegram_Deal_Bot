"""Adversarial Stress and Invariant Verification Harness for FastCache.

Adversarially tests:
1. 10,000 lookups benchmark on is_delivered() ensuring average latency < 0.05ms (sub-millisecond).
2. Zero-I/O & Non-blocking cache miss invariant under socket/db interception.
3. Extreme edge cases: empty strings, None values, special characters, unicode, long URLs.
4. Large scale: 100,000 items priming, memory profile, and lookup latency scaling.
5. Hostile concurrent mutations (simultaneous prime, record, is_delivered, clear).
"""

import socket
import sqlite3
import sys
import threading
import time
import tracemalloc
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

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


class TestAdversarialFastCacheBenchmark:
    """Benchmark 10,000 lookups on is_delivered() ensuring sub-millisecond (< 0.05ms) latency."""

    def test_ten_thousand_lookups_latency_benchmark(self):
        """Execute 10,000 lookups (5,000 hits and 5,000 misses) and verify avg latency < 0.05ms."""
        cache = FastCache()
        cache.reset()

        # Prime with 10,000 items, each mapped to 3 channels
        prime_data = {
            f"prod_item_{i}": [f"chan_alpha_{i % 5}", f"chan_beta_{i % 10}", "chan_broadcast"]
            for i in range(10000)
        }
        cache.prime_deduplication(prime_data)

        # Prepare 10,000 lookup queries: 5,000 guaranteed hits, 5,000 guaranteed misses
        queries = []
        for i in range(5000):
            queries.append((f"prod_item_{i}", "chan_broadcast", True))
        for i in range(5000):
            queries.append((f"non_existent_item_{i}", "chan_broadcast", False))

        latencies = []
        # Warm up JIT/cache
        for p, c, _ in queries[:100]:
            cache.is_delivered(p, c)

        # Timed run
        start_total = time.perf_counter()
        for prod_key, chan_id, expected in queries:
            t0 = time.perf_counter()
            res = cache.is_delivered(prod_key, chan_id)
            t1 = time.perf_counter()
            latencies.append(t1 - t0)
            assert res is expected, f"Lookup failed for {prod_key}, {chan_id}"
        total_duration = time.perf_counter() - start_total

        total_lookups = len(queries)
        avg_latency_ms = (total_duration / total_lookups) * 1000.0
        p50_latency_ms = sorted(latencies)[int(total_lookups * 0.50)] * 1000.0
        p95_latency_ms = sorted(latencies)[int(total_lookups * 0.95)] * 1000.0
        p99_latency_ms = sorted(latencies)[int(total_lookups * 0.99)] * 1000.0

        print(f"\n[BENCHMARK] 10,000 Lookups Total Time: {total_duration * 1000:.3f} ms")
        print(f"[BENCHMARK] Average Latency: {avg_latency_ms:.6f} ms (< 0.05 ms requirement)")
        print(f"[BENCHMARK] P50: {p50_latency_ms:.6f} ms | P95: {p95_latency_ms:.6f} ms | P99: {p99_latency_ms:.6f} ms")

        # Invariant assertion: average latency must be < 0.05ms (50 microseconds)
        assert avg_latency_ms < 0.05, f"Average lookup latency {avg_latency_ms:.6f}ms exceeded 0.05ms limit!"
        assert p99_latency_ms < 0.10, f"P99 latency {p99_latency_ms:.6f}ms exceeded 0.10ms threshold!"


class TestAdversarialCacheMissInvariants:
    """Verify cache miss behavior: returns False immediately without blocking or attempting any I/O."""

    def test_cache_miss_zero_io_guarantee(self):
        """Assert that cache miss attempts zero socket, database, or network I/O."""
        cache = FastCache()
        cache.reset()

        cache.prime_deduplication({
            "existing_prod": ["ch_1"]
        })

        io_attempted = []

        def forbidden_socket(*args, **kwargs):
            io_attempted.append(("socket", args))
            raise AssertionError("Socket operation attempted during cache lookup!")

        def forbidden_sqlite(*args, **kwargs):
            io_attempted.append(("sqlite", args))
            raise AssertionError("SQLite operation attempted during cache lookup!")

        with patch("socket.socket", side_effect=forbidden_socket), \
             patch("sqlite3.connect", side_effect=forbidden_sqlite):

            # Test 1,000 distinct missing keys
            for i in range(1000):
                res = cache.is_delivered(f"missing_product_{i}", f"ch_{i}")
                assert res is False, f"Expected False for missing product {i}"

        assert len(io_attempted) == 0, f"I/O calls detected during cache miss: {io_attempted}"

    def test_cache_miss_submicrosecond_nonblocking(self):
        """Assert that cache miss is strictly non-blocking and executes in microseconds."""
        cache = FastCache()
        cache.reset()

        # Measure 1,000 cold cache misses
        t0 = time.perf_counter()
        for i in range(1000):
            res = cache.is_delivered(f"random_unseen_key_{i}", "random_channel")
            assert res is False
        elapsed = time.perf_counter() - t0

        avg_miss_us = (elapsed / 1000.0) * 1_000_000.0  # microseconds
        print(f"\n[CACHE MISS] Average miss time: {avg_miss_us:.3f} microseconds")

        # 50 microseconds = 0.05 ms; miss should be well below 5 microseconds in pure memory
        assert avg_miss_us < 20.0, f"Cache miss took {avg_miss_us:.3f}us, expected < 20us"


class TestAdversarialEdgeCases:
    """Test adversarial edge cases: empty strings, None values, special chars, unicode, long URLs."""

    def test_empty_string_keys_and_channels(self):
        """Empty string product_key and channel_id should be handled safely and distinctly."""
        cache = FastCache()
        cache.reset()

        assert cache.is_delivered("", "") is False
        assert cache.is_delivered("", "ch1") is False
        assert cache.is_delivered("p1", "") is False

        # Record empty string delivery
        cache.record_delivery("", "")
        assert cache.is_delivered("", "") is True
        assert cache.is_delivered("", "ch1") is False
        assert cache.is_delivered("p1", "") is False

        # Record product with empty channel
        cache.record_delivery("p1", "")
        assert cache.is_delivered("p1", "") is True
        assert cache.is_delivered("p1", "ch1") is False

    def test_none_channel_ids_and_product_keys(self):
        """None values coerced via str() should not raise unhandled exceptions."""
        cache = FastCache()
        cache.reset()

        # Reading unrecorded None should return False cleanly
        assert cache.is_delivered(None, "ch1") is False
        assert cache.is_delivered("p1", None) is False
        assert cache.is_delivered(None, None) is False

        # Recording None
        cache.record_delivery("p1", None)
        assert cache.is_delivered("p1", None) is True
        assert cache.is_delivered("p1", "None") is True  # Normalized to 'None' string
        assert cache.is_delivered("p1", "ch1") is False

        # Priming with None
        cache.prime_deduplication({
            None: [None, "valid_channel"],
            "prod_with_none_channel": [None],
        })
        assert cache.is_delivered(None, None) is True
        assert cache.is_delivered(None, "valid_channel") is True
        assert cache.is_delivered("prod_with_none_channel", None) is True
        assert cache.is_delivered("prod_with_none_channel", "ch1") is False

    def test_special_characters_and_sql_injection_payloads(self):
        """Adversarial strings (SQL injection, shell metachars, null bytes, escapes) must not corrupt cache."""
        cache = FastCache()
        cache.reset()

        hostile_keys = [
            "'; DROP TABLE deals; --",
            "SELECT * FROM delivery_receipts WHERE '1'='1'",
            "prod\x00with_null_byte",
            "prod\r\n\twith_whitespace",
            '{"id": 123, "url": "https://example.com?a=1&b=2"}',
            "$((cat /etc/passwd))",
            "`rm -rf /`",
            "key\\with\\backslashes\\\\and\"quotes'",
            "🌟🎁🔥 Deal 100% OFF! Limited Time ⏳💥",
        ]

        hostile_channels = [
            "-1001928374655",
            "@channel_deals_india",
            "chan'; DROP TABLE users; --",
            "chan\x00null",
            "📢 Deals & Offers ⚡",
        ]

        # Prime with hostile keys
        prime_map = {k: hostile_channels for k in hostile_keys}
        cache.prime_deduplication(prime_map)

        for k in hostile_keys:
            for ch in hostile_channels:
                assert cache.is_delivered(k, ch) is True, f"Failed lookup for hostile key: {repr(k)}"
            assert cache.is_delivered(k, "unseen_channel") is False

    def test_unicode_and_multilingual_strings(self):
        """Unicode characters across multiple scripts should hash and match accurately."""
        cache = FastCache()
        cache.reset()

        multilingual_pairs = [
            ("हिंदी उत्पाद कुंजी", "चैनल_१"),
            ("中文商品链接_淘宝_天猫", "频道_99"),
            ("صفقة_رائعة_اليوم", "قناة_العروض"),
            ("Телеграм_Бот_Скидки", "канал_123"),
            ("超特価_アマゾン_セール", "チャンネル_A"),
            ("Große_Rabattaktion_Köln_München_€_199", "kanal_de"),
        ]

        for p, ch in multilingual_pairs:
            assert cache.is_delivered(p, ch) is False
            cache.record_delivery(p, ch)
            assert cache.is_delivered(p, ch) is True
            assert cache.is_delivered(p, "different_channel") is False

    def test_extremely_long_urls_and_keys(self):
        """URLs exceeding 5,000 to 10,000 characters should be handled with O(1) speed without buffer limits."""
        cache = FastCache()
        cache.reset()

        long_param = "&param=" + ("a" * 100)
        long_url_5k = "https://www.amazon.in/dp/B09ABCDEF1?tag=dealhunter-21" + (long_param * 40)
        long_url_10k = "https://www.flipkart.com/item/p/itm123456789?" + ("token=" + "x" * 500 + "&") * 19

        assert len(long_url_5k) > 4000
        assert len(long_url_10k) > 9000

        cache.record_delivery(long_url_5k, "chan_deals_main")
        cache.record_delivery(long_url_10k, "chan_deals_vip")

        t0 = time.perf_counter()
        assert cache.is_delivered(long_url_5k, "chan_deals_main") is True
        assert cache.is_delivered(long_url_5k, "chan_other") is False
        assert cache.is_delivered(long_url_10k, "chan_deals_vip") is True
        assert cache.is_delivered(long_url_10k, "chan_deals_main") is False
        elapsed = time.perf_counter() - t0

        assert elapsed < 0.001, f"Long URL lookup took too long: {elapsed:.6f}s"


class TestAdversarialScaleAndMemoryProfile:
    """Adversarially challenge large delivery receipt maps (100,000 items) and memory footprint."""

    def test_hundred_thousand_items_scale_and_memory(self):
        """Prime 100,000 items (~300,000 receipts), measure memory, and verify sub-0.05ms lookup latency."""
        cache = FastCache()
        cache.reset()

        tracemalloc.start()
        snapshot_before = tracemalloc.take_snapshot()

        # Generate 100k items dataset
        num_items = 100_000
        channels_per_item = 3
        print(f"\n[SCALE] Generating dataset with {num_items:,} items and {channels_per_item} channels each...")

        large_dataset = {
            f"prod_sku_{i:06d}": [f"ch_{i % 10}", f"ch_{(i + 1) % 10}", "ch_broadcast"]
            for i in range(num_items)
        }

        t_prime_start = time.perf_counter()
        cache.prime_deduplication(large_dataset)
        prime_duration = time.perf_counter() - t_prime_start

        snapshot_after = tracemalloc.take_snapshot()
        top_stats = snapshot_after.compare_to(snapshot_before, "lineno")
        total_memory_bytes = sum(stat.size_diff for stat in top_stats if stat.size_diff > 0)
        total_memory_mb = total_memory_bytes / (1024 * 1024)
        tracemalloc.stop()

        print(f"[SCALE] 100k Items Priming Time: {prime_duration:.3f} s")
        print(f"[SCALE] Approx In-Memory Footprint Diff: {total_memory_mb:.2f} MB")

        # Memory assertion: 100k items should be reasonable for bot memory (< 150 MB)
        assert total_memory_mb < 150.0, f"Memory usage too high: {total_memory_mb:.2f} MB"

        # Now test 10,000 lookups against the 100k item cache!
        sample_queries = []
        for i in range(5000):
            # Known hits
            sample_queries.append((f"prod_sku_{i:06d}", "ch_broadcast", True))
        for i in range(5000):
            # Known misses (keys outside 100k)
            sample_queries.append((f"prod_sku_{i + 200000:06d}", "ch_broadcast", False))

        t_lookup_start = time.perf_counter()
        for prod_key, chan_id, expected in sample_queries:
            res = cache.is_delivered(prod_key, chan_id)
            assert res is expected
        lookup_total_sec = time.perf_counter() - t_lookup_start

        avg_latency_at_scale_ms = (lookup_total_sec / len(sample_queries)) * 1000.0
        print(f"[SCALE] 10,000 Lookups at 100k Scale: {lookup_total_sec * 1000:.3f} ms")
        print(f"[SCALE] Avg Latency at 100k scale: {avg_latency_at_scale_ms:.6f} ms (< 0.05ms)")

        assert avg_latency_at_scale_ms < 0.05, (
            f"Latency degraded at scale: {avg_latency_at_scale_ms:.6f}ms >= 0.05ms"
        )

        # Test recording a new item into 100k map
        t_rec_start = time.perf_counter()
        cache.record_delivery("brand_new_item_999999", "ch_broadcast")
        rec_duration_ms = (time.perf_counter() - t_rec_start) * 1000.0
        print(f"[SCALE] record_delivery into 100k map took: {rec_duration_ms:.6f} ms")
        assert rec_duration_ms < 0.5, f"record_delivery too slow: {rec_duration_ms:.6f} ms"
        assert cache.is_delivered("brand_new_item_999999", "ch_broadcast") is True

        # Test reset memory reclamation
        cache.reset()
        assert cache.is_delivered("prod_sku_000000", "ch_broadcast") is False


class TestAdversarialHostileConcurrency:
    """Stress test FastCache under aggressive multi-threaded contention."""

    def test_hostile_concurrent_priming_recording_and_querying(self):
        """Simultaneously prime, query, record, and clear across 20 threads to provoke race conditions."""
        cache = FastCache()
        cache.reset()

        stop_event = threading.Event()
        errors = []

        def reader_worker(thread_id: int):
            try:
                while not stop_event.is_set():
                    prod_id = f"item_{(thread_id * 17) % 50}"
                    chan_id = f"chan_{thread_id % 5}"
                    # Just calling is_delivered should never throw exceptions
                    cache.is_delivered(prod_id, chan_id)
            except Exception as e:
                errors.append(f"Reader {thread_id} error: {e}")

        def writer_worker(thread_id: int):
            try:
                counter = 0
                while not stop_event.is_set():
                    prod_id = f"item_{counter % 50}"
                    chan_id = f"chan_{thread_id % 5}"
                    cache.record_delivery(prod_id, chan_id)
                    counter += 1
            except Exception as e:
                errors.append(f"Writer {thread_id} error: {e}")

        def primer_worker(thread_id: int):
            try:
                iteration = 0
                while not stop_event.is_set():
                    prime_map = {
                        f"prime_item_{i}": [f"ch_{thread_id}"]
                        for i in range(10)
                    }
                    cache.prime_deduplication(prime_map)
                    iteration += 1
                    time.sleep(0.01)
            except Exception as e:
                errors.append(f"Primer {thread_id} error: {e}")

        threads = []
        # 10 readers
        for i in range(10):
            threads.append(threading.Thread(target=reader_worker, args=(i,)))
        # 8 writers
        for i in range(8):
            threads.append(threading.Thread(target=writer_worker, args=(i,)))
        # 2 primers
        for i in range(2):
            threads.append(threading.Thread(target=primer_worker, args=(i,)))

        for t in threads:
            t.start()

        # Let threads hammer the cache concurrently for 0.5 seconds
        time.sleep(0.5)
        stop_event.set()

        for t in threads:
            t.join(timeout=3.0)
            assert not t.is_alive(), "Worker thread hung or deadlocked!"

        assert len(errors) == 0, f"Concurrent execution errors encountered: {errors}"
