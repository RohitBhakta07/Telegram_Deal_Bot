# Milestone 4 Adversarial Challenge Report: Deduplication & Zero-Network Scraping

**Verdict**: **REQUEST_CHANGES**

## 1. Observation

### Observation 1.1: Zero-Network & Latency Benchmark Passed
- In `database/db_manager.py` lines 811-816:
  ```python
  if engine.is_postgres():
      chans = cache.get_setting("_active_channels")
      if chans:
          channel_ids = [str(ch[0] if isinstance(ch, (list, tuple)) else ch) for ch in chans]
          return all(cache.is_delivered(pkey, ch_id) for ch_id in channel_ids)
      return cache.is_delivered(pkey, "")
  ```
- When `engine.is_postgres()` is True, monkeypatching all database connection factories (`engine.get_db_connection`, `engine.get_pool`, `db_manager._get_connection`, `engine.connect_postgres`) to raise `AssertionError` confirmed that **ZERO** database connections or cursors are invoked on both cache hits and cache misses.
- Latency benchmark across 10,000 iterations:
  - Cache Hit Mean: `0.00307 ms` (< 0.05 ms threshold)
  - Cache Miss Mean: `0.00321 ms` (< 0.05 ms threshold)
  - Empirically confirms sub-millisecond in-memory resolution (~15x faster than requirement).

### Observation 1.2: `affExtParam1` & `affExtParam2` Tracking Params Not Stripped Due to Case Mismatch
- In `database/outbox.py` lines 26-40:
  ```python
  TRACKING_QUERY_PARAMS = frozenset({
      "affid",
      "affExtParam1",
      "affExtParam2",
      "tag",
      "utm_source",
      ...
  })
  ```
- In `database/outbox.py` line 63:
  ```python
  clean_query = {k: v for k, v in query.items() if k.lower() not in TRACKING_QUERY_PARAMS}
  ```
- Verbatim Reproduction Command:
  ```powershell
  .\.venv\Scripts\python.exe -c "from database.outbox import extract_product_key; u1 = 'https://example.com/product?affExtParam1=click_111'; u2 = 'https://example.com/product?affExtParam1=click_222'; print(extract_product_key(u1) == extract_product_key(u2))"
  ```
- Verbatim Output:
  ```text
  False
  ```
  `k.lower()` evaluates to `"affextparam1"` which is NOT in `TRACKING_QUERY_PARAMS` because `"affExtParam1"` is camelCase. The tracking parameter remains in the product key (`path:example.com/product?affExtParam1=click_111` vs `path:example.com/product?affExtParam1=click_222`), completely defeating deduplication for affiliate URLs without PID.

### Observation 1.3: Preloaded 5,000 Legacy Deals Ignored in PostgreSQL Mode When Channels Exist
- In `database/db_manager.py` lines 193-205:
  ```python
  # Also load recent sent_deals for legacy links without delivery_receipts
  try:
      sql = _t("SELECT original_link FROM sent_deals ORDER BY id DESC LIMIT 5000")
      cur.execute(sql)
      for (orig_link,) in cur.fetchall():
          if orig_link:
              pkey = extract_product_key(orig_link)
              if pkey not in receipt_map:
                  receipt_map[pkey] = {""}
              else:
                  receipt_map[pkey].add("")
  ```
- In `database/db_manager.py` lines 811-816:
  ```python
  if engine.is_postgres():
      chans = cache.get_setting("_active_channels")
      if chans:
          channel_ids = [str(ch[0] if isinstance(ch, (list, tuple)) else ch) for ch in chans]
          return all(cache.is_delivered(pkey, ch_id) for ch_id in channel_ids)
      return cache.is_delivered(pkey, "")
  ```
- When active channels exist, `is_link_already_sent()` checks `all(cache.is_delivered(pkey, ch_id) for ch_id in channel_ids)`. It never checks `cache.is_delivered(pkey, "")`.
- Verbatim Reproduction Command:
  ```powershell
  .\.venv\Scripts\python.exe -c "from database import db_manager, engine; from database.cache import get_fast_cache; db_manager.init_db(); db_manager.add_channel('@my_channel', 'My Channel'); db_manager.save_deal('Deal A', 'https://flipkart.com/item/p/itm123?pid=LEGACY1', 'http://aff'); db_manager.preload_cache(); engine.is_postgres = lambda: True; print('Is legacy deal sent in PG mode?', db_manager.is_link_already_sent('https://flipkart.com/item/p/itm123?pid=LEGACY1'))"
  ```
- Verbatim Output:
  ```text
  Is legacy deal sent in PG mode? False
  ```
  All 5,000 preloaded legacy deals and any deal posted with `save_deal(title, link, ...)` without `channel_id` return `False` during scraping in PostgreSQL mode, causing duplicate posts to Telegram channels.

### Observation 1.4: URL Normalization Edge Cases in `extract_product_key()`
1. **Case-insensitive PID extraction**:
   - In `database/outbox.py` line 52:
     ```python
     if "pid" in query and query["pid"]:
     ```
   - Verbatim Reproduction:
     ```powershell
     .\.venv\Scripts\python.exe -c "from database.outbox import extract_product_key; print(extract_product_key('https://www.flipkart.com/item?PID=MOBG12345'))"
     ```
     Yields `path:www.flipkart.com/item?PID=MOBG12345` instead of `pid:MOBG12345`.
2. **Domain Case Sensitivity**:
   - In `database/outbox.py` line 65:
     ```python
     norm_path = (f"{parts.netloc}{parts.path}" if parts.netloc else parts.path).rstrip("/")
     ```
     `https://FKRT.it/xyz` yields `path:FKRT.it/xyz`, while `https://fkrt.it/xyz` yields `path:fkrt.it/xyz`.
3. **Query Parameter Ordering**:
   - In `database/outbox.py` line 64:
     ```python
     clean_qs = urlencode(clean_query, doseq=True)
     ```
     `?size=XL&color=blue` vs `?color=blue&size=XL` yield distinct keys: `path:example.com/item?size=XL&color=blue` vs `path:example.com/item?color=blue&size=XL`.

### Observation 1.5: Runtime Channel Mutation Cache Sync
- In `database/db_manager.py` lines 1009-1040, `add_channel()` and `delete_channel()` execute SQL `INSERT`/`DELETE` against the `channels` table, but neither updates nor invalidates `_active_channels` in `FastCache`.
- Verbatim Reproduction:
  ```powershell
  .\.venv\Scripts\python.exe -c "from database import db_manager; from database.cache import get_fast_cache; db_manager.init_db(); cache = get_fast_cache(); print('Before:', cache.get_setting('_active_channels')); db_manager.add_channel('@test_new_chan', 'Test Channel'); print('After:', cache.get_setting('_active_channels'))"
  ```
- Verbatim Output:
  ```text
  Before: []
  After: []
  ```
  If a channel is added or deleted at runtime after startup, `_active_channels` in cache becomes stale.

---

## 2. Logic Chain

1. **Premise**: The primary goal of Milestone 4 is zero-network latency scraping deduplication and strict duplicate prevention across PostgreSQL and SQLite backends without regressions.
2. **From Observation 1.1**: The zero-network architecture constraint is structurally met by `is_link_already_sent()` in PG mode (0 DB calls, ~0.003ms latency).
3. **From Observation 1.2**: In `database/outbox.py`, comparing lowercase `k.lower()` against camelCase `"affExtParam1"` in `TRACKING_QUERY_PARAMS` causes tracking parameter stripping to fail. Because affiliate link click identifiers vary per click, identical product links with different affiliate click IDs yield different product keys. This causes duplicate deals to be published.
4. **From Observation 1.3**: In `database/db_manager.py`, `preload_cache()` loads 5,000 legacy records into `receipt_map` using global receipt channel `""`. However, in `is_link_already_sent()`, when `_active_channels` is populated, the code tests only `all(cache.is_delivered(pkey, ch_id) for ch_id in channel_ids)`. It never tests `cache.is_delivered(pkey, "")`. Consequently, all 5,000 preloaded legacy deals and deals saved with `save_deal(..., channel_id=None)` evaluate to `False`, directly causing duplicate postings on PostgreSQL.
5. **From Observation 1.4**: In `database/outbox.py`, lack of case-insensitive check for `PID`, lack of domain lowercasing, and unsorted query parameter dictionary serialization introduce preventable deduplication key misses.
6. **From Observation 1.5**: In `database/db_manager.py`, `add_channel()` and `delete_channel()` do not maintain write-through synchronization for `_active_channels` in `FastCache`.
7. **Conclusion**: While the zero-network scraping and latency requirements are met, the deduplication logic contains critical flaws that will cause duplicate deals in production. Therefore, changes must be requested.

---

## 3. Caveats

- In SQLite mode, `is_link_already_sent()` falls back to local database queries if the cache does not match, so the legacy deal bug is masked during local SQLite tests. It only surfaces under PostgreSQL mode (`is_postgres() == True`).
- No other areas of Milestone 4 are impaired; the connection routing, parameter translation, and category caching behave properly.

---

## 4. Conclusion

**Verdict: REQUEST_CHANGES**

The Worker must address the following actionable fixes:

1. **Fix `TRACKING_QUERY_PARAMS` casing in `database/outbox.py`**:
   - Normalize `TRACKING_QUERY_PARAMS` to all lowercase strings:
     ```python
     TRACKING_QUERY_PARAMS = frozenset({
         "affid",
         "affextparam1",
         "affextparam2",
         "tag",
         "utm_source",
         "utm_medium",
         "utm_campaign",
         "utm_term",
         "utm_content",
         "cmpid",
         "marketplace",
         "otracker",
         "otracker1",
     })
     ```
2. **Fix `is_link_already_sent()` in `database/db_manager.py` to recognize global delivery `""` in PostgreSQL mode**:
   - In lines 811-816:
     ```python
     if engine.is_postgres():
         if cache.is_delivered(pkey, ""):
             return True
         chans = cache.get_setting("_active_channels")
         if chans:
             channel_ids = [str(ch[0] if isinstance(ch, (list, tuple)) else ch) for ch in chans]
             return all(cache.is_delivered(pkey, ch_id) for ch_id in channel_ids)
         return False
     ```
   - Also in SQLite mode (line 822), permit `cache.is_delivered(pkey, "")` to prevent unnecessary fallback queries.
3. **Enhance `extract_product_key()` in `database/outbox.py`**:
   - Check `pid` parameter case-insensitively (`any(k.lower() == "pid" ...)`).
   - Normalize domain to lowercase (`parts.netloc.lower()`).
   - Sort query parameters when encoding clean query (`urlencode(sorted(clean_query.items()), doseq=True)`).
4. **Update `add_channel()` and `delete_channel()` in `database/db_manager.py`**:
   - Update or reload `_active_channels` in `FastCache` after successful database mutations.

---

## 5. Verification Method

Once the worker implements the requested fixes, verify independently with the following commands:

```powershell
# 1. Verify affExtParam stripping
.\.venv\Scripts\python.exe -c "from database.outbox import extract_product_key; u1 = 'https://example.com/item?affExtParam1=click1'; u2 = 'https://example.com/item?affExtParam1=click2'; assert extract_product_key(u1) == extract_product_key(u2)"

# 2. Verify legacy preloaded sent_deals recognized in PG mode
.\.venv\Scripts\python.exe -c "from database import db_manager, engine; from database.cache import get_fast_cache; cache = get_fast_cache(); cache.reset(); cache.set_setting('_active_channels', ['@chan1']); cache.prime_deduplication({'pid:LEGACY': {''}}); engine.is_postgres = lambda: True; assert db_manager.is_link_already_sent('https://flipkart.com/item?pid=LEGACY') is True"

# 3. Verify PID and domain case normalization and query param order stability
.\.venv\Scripts\python.exe -c "from database.outbox import extract_product_key; assert extract_product_key('https://FKRT.it/xyz') == extract_product_key('https://fkrt.it/xyz'); assert extract_product_key('https://flipkart.com/item?PID=ABC') == 'pid:ABC'; assert extract_product_key('https://ex.com/p?a=1&b=2') == extract_product_key('https://ex.com/p?b=2&a=1')"

# 4. Run full test suite for zero regressions
.\.venv\Scripts\python.exe -m pytest -q
```

Invalidation conditions: Any failure in the verification commands above or any remote database call emitted during `is_link_already_sent()` under PostgreSQL mode.
