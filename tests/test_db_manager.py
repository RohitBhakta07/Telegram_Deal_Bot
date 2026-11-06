"""Tests for database manager module."""
import os
import pytest
from database import db_manager


@pytest.fixture
def temp_db(tmp_path):
    """Use isolated temp database for testing."""
    db_path = tmp_path / "test.db"
    original_path = db_manager.DB_PATH
    db_manager.DB_PATH = str(db_path)
    db_manager.init_db()
    yield db_path
    db_manager.DB_PATH = original_path


class TestInit:
    def test_db_creates_tables(self, temp_db):
        """Database file should exist after init."""
        assert os.path.exists(temp_db)

    def test_settings_read_write(self, temp_db):
        """Should be able to write and read settings."""
        db_manager.update_setting('TEST_KEY', 'TEST_VALUE')
        assert db_manager.get_setting('TEST_KEY') == 'TEST_VALUE'

    def test_default_admin_exists(self, temp_db):
        """Default admin should be created on init."""
        username = db_manager.get_admin_username()
        assert username is not None


class TestAuthentication:
    def test_default_admin_has_no_known_password(self, temp_db):
        """Fresh databases must not expose a predictable login."""
        assert not db_manager.verify_admin('admin', 'admin123')

    def test_verify_wrong_password(self, temp_db):
        """Wrong password should fail."""
        assert not db_manager.verify_admin('admin', 'wrongpass')

    def test_verify_nonexistent_user(self, temp_db):
        """Non-existent user should fail."""
        assert not db_manager.verify_admin('ghost', 'pass')

    def test_password_update(self, temp_db):
        """Password should be updatable and verifiable."""
        db_manager.update_admin_password('admin', 'newpassword123')
        assert db_manager.verify_admin('admin', 'newpassword123')
        assert not db_manager.verify_admin('admin', 'admin123')

    def test_password_policy_is_enforced_in_database_layer(self, temp_db):
        with pytest.raises(ValueError):
            db_manager.update_admin_password('admin', 'ab')


class TestCategories:
    def test_add_category(self, temp_db):
        """Should add and retrieve a category."""
        db_manager.add_category('Test', 'keyword1, keyword2', 50, 'HIGH', 'hot_deal')
        cats = db_manager.get_all_categories()
        assert len(cats) >= 1
        assert cats[0][1] == 'Test'

    def test_category_default_priority(self, temp_db):
        """Default priority should be MEDIUM."""
        db_manager.add_category('NoPrio', 'kw1', 30)
        cats = db_manager.get_all_categories()
        found = [c for c in cats if c[1] == 'NoPrio']
        assert found
        assert found[0][4] == 'MEDIUM'

    def test_delete_category(self, temp_db):
        """Should delete a category by id."""
        db_manager.add_category('ToDelete', 'kw', 40)
        cats = db_manager.get_all_categories()
        cat_id = cats[0][0]
        db_manager.delete_category(cat_id)
        assert len(db_manager.get_all_categories()) == 0

    def test_update_category(self, temp_db):
        """Should update a category."""
        db_manager.add_category('Original', 'kw1', 40)
        cats = db_manager.get_all_categories()
        cat_id = cats[0][0]
        db_manager.update_category(cat_id, 'Updated', 'kw1, kw2', 50, 'HIGH', 'mega_loot')
        updated = db_manager.get_all_categories()
        assert updated[0][1] == 'Updated'
        assert updated[0][3] == 50
        assert updated[0][4] == 'HIGH'


class TestFlashKeywords:
    def test_add_flash(self, temp_db):
        """Should add and retrieve flash keywords."""
        db_manager.add_flash_keyword('iphone', 80)
        items = db_manager.get_all_flash_keywords()
        assert len(items) >= 1
        assert items[0][1] == 'iphone'

    def test_delete_flash(self, temp_db):
        """Should delete flash keyword."""
        db_manager.add_flash_keyword('test', 50)
        items = db_manager.get_all_flash_keywords()
        kid = items[0][0]
        db_manager.delete_flash_keyword(kid)
        assert len(db_manager.get_all_flash_keywords()) == 0


class TestChannels:
    def test_add_channel(self, temp_db):
        """Should add a channel."""
        db_manager.add_channel('@test', 'TestCh')
        assert len(db_manager.get_all_channels()) == 1

    def test_duplicate_channel(self, temp_db):
        """Duplicate channel should fail silently."""
        db_manager.add_channel('@dup', 'First')
        db_manager.add_channel('@dup', 'Second')
        assert len(db_manager.get_all_channels()) == 1

    def test_delete_channel(self, temp_db):
        """Should delete a channel."""
        db_manager.add_channel('@del', 'DeleteMe')
        db_manager.delete_channel('@del')
        assert len(db_manager.get_all_channels()) == 0


class TestDeals:
    def test_save_deal(self, temp_db):
        """Should save a deal."""
        db_manager.save_deal('Test Deal', 'http://link1', 'http://aff1', 'General')
        assert db_manager.get_total_deals_count() >= 1

    def test_duplicate_link(self, temp_db):
        """Duplicate link should not raise error."""
        db_manager.save_deal('D1', 'http://dup', 'http://aff', 'G')
        db_manager.save_deal('D2', 'http://dup', 'http://aff2', 'G')
        assert db_manager.get_total_deals_count() == 1

    def test_is_link_sent(self, temp_db):
        """Should detect already-sent links."""
        db_manager.save_deal('D', 'http://unique', 'http://aff', 'G')
        assert db_manager.is_link_already_sent('http://unique')
        assert not db_manager.is_link_already_sent('http://nonexistent')

    def test_clear_all_deals(self, temp_db):
        """Should clear all deals."""
        db_manager.save_deal('D', 'http://l', 'http://a', 'G')
        db_manager.clear_all_deals()
        assert db_manager.get_total_deals_count() == 0


class TestPriorityWeights:
    def test_normalize_priority(self):
        assert db_manager.normalize_priority('HIGH') == 'HIGH'
        assert db_manager.normalize_priority('low') == 'LOW'
        assert db_manager.normalize_priority('invalid') == 'MEDIUM'
        assert db_manager.normalize_priority('') == 'MEDIUM'
        assert db_manager.normalize_priority(None) == 'MEDIUM'

    def test_priority_weights(self):
        assert db_manager.get_priority_weight('HIGH') == 4
        assert db_manager.get_priority_weight('MEDIUM') == 2
        assert db_manager.get_priority_weight('LOW') == 1

    def test_keyword_weights(self, temp_db):
        """Higher priority categories should give higher keyword weights."""
        db_manager.add_category('High', 'kw1, kw2', 50, 'HIGH')
        db_manager.add_category('Low', 'kw2, kw3', 30, 'LOW')
        cats = db_manager.get_all_categories()
        weights = db_manager.build_keyword_weights(cats)
        # kw2 appears in both HIGH and LOW, should get max (4)
        assert weights.get('kw2') == 4
        assert weights.get('kw1') == 4
        assert weights.get('kw3') == 1

    def test_order_by_priority(self, temp_db):
        """HIGH priority categories should appear before LOW."""
        db_manager.add_category('LowPrio', 'lkw', 10, 'LOW')
        db_manager.add_category('HighPrio', 'hkw', 10, 'HIGH')
        cats = db_manager.get_all_categories()
        ordered = db_manager.order_categories_by_priority(cats)
        # HIGH priority should come first
        assert ordered[0][1] == 'HighPrio'


class TestCacheAndEngineIntegration:
    def test_cache_preloaded_on_init_db(self, temp_db):
        """init_db should preload settings, categories, and delivery receipts into FastCache."""
        from database.cache import get_fast_cache
        cache = get_fast_cache()
        assert cache is not None
        # Default settings should be preloaded in cache
        assert cache.get_setting("DEFAULT_POST_FORMAT") == "hot_deal"

    def test_is_link_already_sent_hits_fast_cache(self, temp_db):
        """is_link_already_sent returns True immediately on FastCache hit without DB query."""
        from database.cache import get_fast_cache
        from database.outbox import extract_product_key
        cache = get_fast_cache()
        db_manager.add_channel("@chan1", "Channel 1")
        url = "https://www.flipkart.com/item/p/itm12345?pid=TESTPID1"
        pkey = extract_product_key(url)

        # Before delivery, should be False
        assert not db_manager.is_link_already_sent(url)

        # Record directly in cache
        cache.record_delivery(pkey, "@chan1")
        # Should now be True from cache
        assert db_manager.is_link_already_sent(url)

    def test_is_link_already_sent_postgres_zero_network_miss(self, temp_db, monkeypatch):
        """When in postgres mode, cache miss returns False immediately without DB query."""
        from database import engine
        monkeypatch.setattr(engine, "is_postgres", lambda: True)
        from database.cache import get_fast_cache
        cache = get_fast_cache()
        cache.reset()

        url = "https://www.flipkart.com/item/p/itm99999?pid=UNSEENPID"
        # Zero-network scraping rule asserts immediate False
        assert db_manager.is_link_already_sent(url) is False

    def test_save_deal_and_record_channel_delivery_write_through(self, temp_db):
        """save_deal and record_channel_delivery update both database and FastCache immediately."""
        from database.cache import get_fast_cache
        from database.outbox import extract_product_key
        cache = get_fast_cache()

        # Channel delivery write-through
        url = "https://www.flipkart.com/item/p/itm11111?pid=WRITE1"
        pkey = extract_product_key(url)
        assert not cache.is_delivered(pkey, "@mychan")

        db_manager.record_channel_delivery(url, "@mychan")
        assert cache.is_delivered(pkey, "@mychan")

        # Save deal write-through
        url2 = "https://www.flipkart.com/item/p/itm22222?pid=WRITE2"
        pkey2 = extract_product_key(url2)
        db_manager.save_deal("Title", url2, "http://aff", "General")
        assert cache.is_delivered(pkey2, "") or any(cache.is_delivered(pkey2, ch[0]) for ch in db_manager.get_all_channels()) or cache.is_delivered(pkey2, "@mychan")

    def test_category_mutations_invalidate_cache(self, temp_db):
        """Adding, updating, and deleting categories invalidates category cache."""
        from database.cache import get_fast_cache
        cache = get_fast_cache()
        cache.set_categories([{"id": 999, "name": "Fake", "priority": "HIGH"}])
        assert cache.get_categories() is not None

        # Add category invalidates
        cid = db_manager.add_category("NewCat", "kw", 50, "MEDIUM")
        assert cache.get_categories() is None

        # Repopulate
        db_manager.get_all_categories()
        assert cache.get_categories() is not None

        # Update category invalidates
        db_manager.update_category(cid, "NewCatUpdated", "kw", 60, "HIGH")
        assert cache.get_categories() is None

        # Repopulate
        db_manager.get_all_categories()
        assert cache.get_categories() is not None

        # Delete category invalidates
        db_manager.delete_category(cid)
        assert cache.get_categories() is None

    def test_outbox_delivery_integration_with_fast_cache(self, temp_db):
        """Outbox delivery completion updates FastCache and is_product_delivered_to_channel uses cache."""
        from database import outbox
        from database.cache import get_fast_cache
        from telegram.delivery_result import SendResult
        cache = get_fast_cache()

        pkey = "pid:OUTBOXTEST1"
        chan = "@outbox_chan"
        assert not outbox.is_product_delivered_to_channel(pkey, chan)

        # 1. Complete claim delivered write-through
        outbox.complete_claim_delivered(
            product_key=pkey,
            channel_id=chan,
            job_id="job_test_1",
            message_ids=[101],
        )
        assert cache.is_delivered(pkey, chan)
        assert outbox.is_product_delivered_to_channel(pkey, chan)

        # 2. Finish attempt outcome=delivered write-through
        pkey2 = "pid:OUTBOXTEST2"
        job_id = outbox.enqueue_job(
            payload={"product_key": pkey2, "deal": {"title": "T"}},
            channel_ids=[chan],
        )
        outbox.finish_attempt(
            job_id=job_id,
            channel_id=chan,
            result=SendResult(outcome="delivered", message_ids=[102]),
        )
        assert cache.is_delivered(pkey2, chan)
        assert outbox.is_product_delivered_to_channel(pkey2, chan)


class TestMilestone4Remediation:
    def test_double_query_translation_prevention(self, monkeypatch):
        """Queries passed to _PGCursorProxy execute cleanly without double-escaping placeholders into %%s."""
        from unittest.mock import MagicMock
        from database.db_manager import _PGCursorProxy

        mock_raw_cur = MagicMock()
        proxy = _PGCursorProxy(mock_raw_cur)

        # 1. Query already translated with _t (contains %s)
        sql_with_percent_s = "SELECT value FROM settings WHERE key = %s"
        proxy.execute(sql_with_percent_s, ("DEFAULT_POST_FORMAT",))
        called_sql = mock_raw_cur.execute.call_args[0][0]
        assert called_sql == "SELECT value FROM settings WHERE key = %s"
        assert "%%s" not in called_sql

        # 2. Query untranslated (contains ?)
        sql_with_question_mark = "SELECT value FROM settings WHERE key = ?"
        proxy.execute(sql_with_question_mark, ("DEFAULT_POST_FORMAT",))
        called_sql2 = mock_raw_cur.execute.call_args[0][0]
        assert called_sql2 == "SELECT value FROM settings WHERE key = %s"
        assert "%%s" not in called_sql2

        # 3. Executemany does not double translate
        proxy.executemany("INSERT INTO t (col) VALUES (%s)", [("val1",), ("val2",)])
        called_sql3 = mock_raw_cur.executemany.call_args[0][0]
        assert called_sql3 == "INSERT INTO t (col) VALUES (%s)"

    def test_outbox_connection_pool_no_leak(self, monkeypatch):
        """Consecutive outbox calls must close connections and return them to pool without leak."""
        from unittest.mock import MagicMock
        from database import engine, outbox

        class MockPool:
            def __init__(self, capacity=10):
                self.capacity = capacity
                self.checked_out = 0
            def getconn(self):
                if self.checked_out >= self.capacity:
                    raise RuntimeError("POOL EXHAUSTION! All connections checked out and not returned.")
                self.checked_out += 1
                mock_conn = MagicMock()
                mock_cur = MagicMock()
                mock_cur.fetchall.return_value = []
                mock_conn.cursor.return_value = mock_cur
                return mock_conn
            def putconn(self, conn):
                self.checked_out -= 1

        pool = MockPool(capacity=5)
        monkeypatch.setattr(engine, "_pg_pool", pool)
        monkeypatch.setattr(engine, "is_postgres", lambda: True)

        # Execute 25 consecutive outbox calls (more than capacity 5)
        for _ in range(25):
            outbox.get_unresolved_claims()

        assert pool.checked_out == 0

    def test_pg_connection_proxy_rollback_on_close(self):
        """_PGConnectionProxy.close() safely rolls back transactions to avoid pool poisoning."""
        from unittest.mock import MagicMock
        from database.db_manager import _PGConnectionProxy

        mock_conn = MagicMock()
        mock_pool = MagicMock()
        proxy = _PGConnectionProxy(mock_conn, mock_pool)

        try:
            try:
                raise ValueError("Simulated DB failure")
            finally:
                proxy.close()
        except ValueError:
            pass

        assert mock_conn.rollback.called
        assert mock_pool.putconn.called

    def test_is_link_already_sent_postgres_legacy_unchannelized_deal(self, temp_db, monkeypatch):
        """is_link_already_sent identifies deals saved without channel_id in PostgreSQL mode."""
        from database import engine
        from database.cache import get_fast_cache

        cache = get_fast_cache()
        cache.reset()
        cache.set_setting("_active_channels", [("@active_chan", "Active Channel")])

        url = "https://www.flipkart.com/item/p/itm123?pid=UNCHANNELIZED1"
        # 1. Save deal without channel_id (writes through cache.record_delivery(pkey, ""))
        db_manager.save_deal("Test Deal", url, "http://aff", "General")

        # 2. Switch to PostgreSQL mode with zero-network scraping rule
        monkeypatch.setattr(engine, "is_postgres", lambda: True)

        def fail_if_db_called(*args, **kwargs):
            raise AssertionError("Database should not be queried in PostgreSQL scraping mode!")
        monkeypatch.setattr(db_manager, "_get_connection", fail_if_db_called)

        assert db_manager.is_link_already_sent(url) is True

    def test_resolve_claim_suppress_write_through(self, temp_db):
        """resolve_claim with action='suppress' executes cleanly and records delivery in FastCache."""
        from database import outbox
        from database.cache import get_fast_cache

        cache = get_fast_cache()
        cache.reset()

        pkey = "pid:SUPPRESS_TEST_1"
        chan = "@suppress_chan"
        success = outbox.resolve_claim(pkey, chan, "suppress", "Operator duplicate suppression", "operator_1")
        assert success is True
        assert cache.is_delivered(pkey, chan)

    def test_tracking_params_lowercase_and_pid_case_insensitivity(self):
        """Affiliate click tracking params are stripped regardless of case, and PID is extracted case-insensitively."""
        from database.outbox import extract_product_key

        # CamelCase affiliate tracking parameter
        u1 = "https://example.com/item?affExtParam1=click_111"
        u2 = "https://example.com/item?affExtParam1=click_222"
        assert extract_product_key(u1) == extract_product_key(u2)

        # Upper case PID
        u_upper_pid = "https://www.flipkart.com/item?PID=UPPER123"
        assert extract_product_key(u_upper_pid) == "pid:UPPER123"

        # Query param sorting
        u_sort1 = "https://example.com/item?b=2&a=1"
        u_sort2 = "https://example.com/item?a=1&b=2"
        assert extract_product_key(u_sort1) == extract_product_key(u_sort2)

    def test_channel_mutations_synchronize_cache(self, temp_db):
        """add_channel and delete_channel synchronize _active_channels in FastCache."""
        from database.cache import get_fast_cache
        cache = get_fast_cache()

        db_manager.add_channel("@sync_chan", "Sync Channel")
        chans = cache.get_setting("_active_channels")
        assert any(c[0] == "@sync_chan" for c in chans)

        db_manager.delete_channel("@sync_chan")
        chans_after = cache.get_setting("_active_channels")
        assert not any(c[0] == "@sync_chan" for c in chans_after)

