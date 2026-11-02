"""Unit and integration tests for Task 5:
- Structured scraper reporting (SearchResult)
- Success with zero deals, blocked pages, parser failure, partial fetches
- Browser initialization failure
- Queue full behavior and screenshot cleanup
- Backward compatibility wrapper scrape_keyword_full
- Mocked normal-round dispatch using composed queries from the dynamic category tree
"""
import os
import queue
import time
from unittest.mock import Mock, patch

import pytest

from analyzer.search_models import SearchResult, CategoryRecord
from database import category_repository, db_manager, migrations
from scraper import flipkart
import main


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    """Set up an isolated database with schema v3."""
    db_file = tmp_path / "test_task5.db"
    db_path = str(db_file)
    monkeypatch.setattr(db_manager, "DB_PATH", db_path)
    migrations.run_migrations(db_path)
    return db_path


class TestStructuredScraper:
    def test_successful_search_with_zero_qualifying_deals(self, monkeypatch):
        """A valid search with zero qualifying deals must return status='success'."""
        context = Mock()
        page = Mock()
        page.content.return_value = "<html><body>Results for shoes</body></html>"
        context.new_page.return_value = page
        monkeypatch.setattr(flipkart, "new_context", lambda: context)
        monkeypatch.setattr(flipkart, "scrape_search_page", lambda *args: [])

        deal_queue = queue.PriorityQueue()
        res = flipkart.scrape_keyword_detailed("running shoes", {"max_pages": 1, "min_discount": 50}, deal_queue)

        assert isinstance(res, SearchResult)
        assert res.status == "success"
        assert res.pages_attempted == 1
        assert res.pages_succeeded == 1
        assert res.qualified_count == 0
        assert res.enqueued_count == 0
        context.close.assert_called_once()

    def test_blocked_page_captcha_reporting(self, monkeypatch):
        """A page containing captcha/robot/blocked content marks the search failed."""
        context = Mock()
        page = Mock()
        page.content.return_value = "<html><body>Please solve captcha - access blocked</body></html>"
        context.new_page.return_value = page
        monkeypatch.setattr(flipkart, "new_context", lambda: context)
        monkeypatch.setattr(flipkart, "scrape_search_page", lambda *args: [])

        deal_queue = queue.PriorityQueue()
        res = flipkart.scrape_keyword_detailed("running shoes", {"max_pages": 1}, deal_queue)

        assert res.status == "failed"
        assert res.pages_attempted == 1
        assert res.pages_succeeded == 0
        assert res.error_code == "captcha_or_blocked"

    def test_parser_or_network_failure(self, monkeypatch):
        """Exceptions during page navigation or parsing result in status='failed'."""
        context = Mock()
        page = Mock()
        page.goto.side_effect = TimeoutError("Page load timed out")
        context.new_page.return_value = page
        monkeypatch.setattr(flipkart, "new_context", lambda: context)

        deal_queue = queue.PriorityQueue()
        res = flipkart.scrape_keyword_detailed("running shoes", {"max_pages": 1}, deal_queue)

        assert res.status == "failed"
        assert res.pages_attempted == 1
        assert res.pages_succeeded == 0
        assert res.error_code == "TimeoutError"

    def test_partial_fetch_when_later_page_fails(self, monkeypatch):
        """When page 1 succeeds and page 2 fails, result is partial."""
        context = Mock()
        page1 = Mock()
        page1.content.return_value = "<html><body>Page 1 results</body></html>"
        page2 = Mock()
        page2.goto.side_effect = RuntimeError("Network dropped on page 2")

        pages = [page1, page2]
        context.new_page.side_effect = lambda: pages.pop(0)
        monkeypatch.setattr(flipkart, "new_context", lambda: context)
        monkeypatch.setattr(flipkart, "scrape_search_page", lambda *args: [])

        deal_queue = queue.PriorityQueue()
        res = flipkart.scrape_keyword_detailed("running shoes", {"max_pages": 2}, deal_queue)

        assert res.status == "partial"
        assert res.pages_attempted == 2
        assert res.pages_succeeded == 1

    def test_browser_initialization_failure(self, monkeypatch):
        """Browser context creation failure reports failed with 0 pages attempted."""
        monkeypatch.setattr(flipkart, "new_context", Mock(side_effect=RuntimeError("Playwright crashed")))

        deal_queue = queue.PriorityQueue()
        res = flipkart.scrape_keyword_detailed("running shoes", {"max_pages": 2}, deal_queue)

        assert res.status == "failed"
        assert res.pages_attempted == 0
        assert res.pages_succeeded == 0
        assert res.error_code == "browser_init_failed"

    def test_queue_full_drops_deal_and_cleans_media(self, monkeypatch, tmp_path):
        """When queue is full, un-enqueued deals drop screenshots and enqueue_count is 0."""
        context = Mock()
        page = Mock()
        page.content.return_value = "<html><body>Results</body></html>"
        context.new_page.return_value = page
        monkeypatch.setattr(flipkart, "new_context", lambda: context)

        deal_card = {
            "title": "Nike Revolution 6",
            "link": "https://www.flipkart.com/nike/p/1",
            "price": "₹1999",
            "mrp": "₹4999",
            "discount": "60% Off",
            "rating": "4.2★",
        }
        monkeypatch.setattr(flipkart, "scrape_search_page", lambda *args: [deal_card])
        monkeypatch.setattr(flipkart, "deep_check_product_data", lambda *args: {
            "rating": 4.2,
            "rating_count": 2500,
            "image": "https://img.flipkart.com/1.jpg",
            "title": "Nike Revolution 6 Running Shoes",
            "price": "₹1999",
            "mrp": "₹4999",
            "discount": "60% Off",
        })

        screenshot_file = tmp_path / "proof_drop.png"
        screenshot_file.write_bytes(b"test-image")
        monkeypatch.setattr(flipkart, "capture_price_tag_screenshot", lambda *args: str(screenshot_file))

        # Maxsize=0 queue simulates queue full immediately
        class FullQueue(queue.PriorityQueue):
            def put_nowait(self, item):
                raise queue.Full()

        deal_queue = FullQueue()
        res = flipkart.scrape_keyword_detailed("nike shoes", {"max_pages": 1, "price_screenshot_on": True}, deal_queue)

        assert res.status == "success"
        assert res.qualified_count == 1
        assert res.enqueued_count == 0
        # Screenshot must have been cleaned up because enqueue failed
        assert not screenshot_file.exists()

    def test_legacy_wrapper_returns_integer_enqueued(self, monkeypatch):
        """scrape_keyword_full returns an integer enqueued_count."""
        mock_result = SearchResult(
            status="success",
            pages_attempted=1,
            pages_succeeded=1,
            qualified_count=3,
            enqueued_count=2,
        )
        monkeypatch.setattr(flipkart, "scrape_keyword_detailed", lambda *args, **kwargs: mock_result)

        deal_queue = queue.PriorityQueue()
        count = flipkart.scrape_keyword_full("nike", {}, deal_queue)
        assert count == 2


class TestMainNormalRoundIntegration:
    def test_normal_round_dispatches_composed_query_from_tree(self, isolated_db, monkeypatch):
        """End-to-end mocked normal round selects and dispatches composed query from category tree."""
        # 1. Populate category tree hierarchy
        c_fashion_id = category_repository.add_category(
            name="Fashion",
            search_role="group",
            priority_weight=80,
            min_discount=50,
        )
        c_footwear_id = category_repository.add_category(
            name="Footwear",
            parent_id=c_fashion_id,
            search_role="product",
            search_text="shoes",
            priority_weight=80,
        )
        c_sneakers_id = category_repository.add_category(
            name="Sneakers",
            parent_id=c_footwear_id,
            search_role="product",
            search_text="sneakers",
            priority_weight=80,
        )
        c_nike_id = category_repository.add_category(
            name="Nike",
            parent_id=c_sneakers_id,
            search_role="brand",
            search_text="Nike",
            priority_weight=90,
        )

        dispatched_calls = []

        def mock_scrape_worker_detailed(keyword, settings, deal_queue, skip_link_fn):
            dispatched_calls.append((keyword, settings))
            return SearchResult(
                status="success",
                pages_attempted=1,
                pages_succeeded=1,
                qualified_count=1,
                enqueued_count=1,
            )

        monkeypatch.setattr(main, "scrape_worker_detailed", mock_scrape_worker_detailed)
        monkeypatch.setattr(main, "clear_old_links", lambda: None)
        monkeypatch.setattr(main, "is_link_already_sent", lambda link: False)

        # Mock trends to return empty snapshot so weighted selection runs
        from analyzer.search_models import TrendSnapshot
        monkeypatch.setattr(main, "fetch_trends", lambda **kwargs: TrendSnapshot(
            phrases=[], source="test", fetched_at=100.0, expires_at=200.0, status="unavailable"
        ))

        deal_queue = queue.PriorityQueue()
        stop_event = Mock()
        # Allow one loop iteration then stop
        loop_counter = [0]
        def check_stop():
            loop_counter[0] += 1
            return loop_counter[0] > 1

        stop_event.is_set.side_effect = check_stop
        stop_event.wait.return_value = True

        main._run_rounds(deal_queue, stop_event, ss="OFF")

        # Verify that dispatched call used the composed query "Nike sneakers"
        assert len(dispatched_calls) >= 1
        queries = [call[0] for call in dispatched_calls]
        assert "Nike sneakers" in queries

        # Verify task was persisted and recorded as completed
        tasks = category_repository.get_all_search_tasks()
        assert len(tasks) >= 1
        nike_tasks = [t for t in tasks if t.query == "Nike sneakers"]
        assert len(nike_tasks) == 1
        assert nike_tasks[0].state == "completed"
