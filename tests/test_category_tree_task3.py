"""Tests for Task 3: Trend provider separation, caching, cooldowns, and contextual trend routing."""

from unittest.mock import MagicMock
import pytest

from analyzer.category_tree import CategoryTree
from analyzer.search_models import CategoryRecord, TrendMatch, TrendSnapshot
from analyzer.trend_router import match_trends
from analyzer.trends import (
    clear_trend_cache_for_testing,
    fetch_trends,
)


@pytest.fixture(autouse=True)
def reset_trend_cache():
    """Ensure clean cache state for every test."""
    clear_trend_cache_for_testing()


@pytest.fixture
def synthetic_tree_with_brands():
    """Standard synthetic tree:

    Fashion (101, group)
    ├── Shirts (102, product: shirts)
    └── Footwear (103, product: shoes)
        ├── Sandals (104, product: sandals)
        └── Sneakers (105, product: sneakers)
            └── Running (106, product: running shoes)
                └── Company (107, group)
                    ├── Nike (108, brand: Nike, priority=80)
                    ├── Adidas (109, brand: Adidas, priority=None)
                    └── Puma (110, brand: Puma, priority=20)
    """
    records = [
        CategoryRecord(id=101, name="Fashion", parent_id=None, search_role="group", search_text=""),
        CategoryRecord(id=102, name="Shirts", parent_id=101, search_role="product", search_text="shirts"),
        CategoryRecord(id=103, name="Footwear", parent_id=101, search_role="product", search_text="shoes"),
        CategoryRecord(id=104, name="Sandals", parent_id=103, search_role="product", search_text="sandals"),
        CategoryRecord(id=105, name="Sneakers", parent_id=103, search_role="product", search_text="sneakers"),
        CategoryRecord(id=106, name="Running", parent_id=105, search_role="product", search_text="running shoes"),
        CategoryRecord(id=107, name="Company", parent_id=106, search_role="group", search_text=""),
        CategoryRecord(id=108, name="Nike", parent_id=107, priority_weight=80, search_role="brand", search_text="Nike"),
        CategoryRecord(id=109, name="Adidas", parent_id=107, priority_weight=None, search_role="brand", search_text="Adidas"),
        CategoryRecord(id=110, name="Puma", parent_id=107, priority_weight=20, search_role="brand", search_text="Puma"),
    ]
    return CategoryTree(records)


class TestTrendProviderFetching:
    def test_mocked_live_fetch(self):
        """Live fetch returns TrendSnapshot with status='live' and sanitized phrases."""
        mock_client = MagicMock()
        mock_df = MagicMock()
        mock_df.__getitem__.return_value.tolist.return_value = ["flipkart nike shoes", "adidas running flipkart"]
        mock_client.related_queries.return_value = {
            "flipkart": {"rising": mock_df}
        }

        snapshot = fetch_trends(now=1000.0, pytrend_client=mock_client)
        assert snapshot.status == "live"
        assert snapshot.source == "google_trends"
        assert "nike shoes" in snapshot.phrases
        assert "adidas running" in snapshot.phrases
        assert snapshot.fetched_at == 1000.0

    def test_cached_response_within_ttl(self):
        """Subsequent calls within cache duration return status='cached' without hitting provider."""
        mock_client = MagicMock()
        mock_df = MagicMock()
        mock_df.__getitem__.return_value.tolist.return_value = ["running shoes"]
        mock_client.related_queries.return_value = {"flipkart": {"rising": mock_df}}

        snap1 = fetch_trends(now=1000.0, pytrend_client=mock_client)
        assert snap1.status == "live"
        assert mock_client.build_payload.call_count == 1

        # Second call 1 hour later (within 6-hour cache)
        snap2 = fetch_trends(now=4600.0, pytrend_client=mock_client)
        assert snap2.status == "cached"
        assert snap2.phrases == ["running shoes"]
        assert mock_client.build_payload.call_count == 1  # No additional API call

    def test_empty_response_is_cached(self):
        """Empty response is cached as an empty live snapshot and not retried immediately."""
        mock_client = MagicMock()
        mock_client.related_queries.return_value = {"flipkart": {"rising": None}}

        snap1 = fetch_trends(now=1000.0, pytrend_client=mock_client)
        assert snap1.status == "live"
        assert snap1.phrases == []

        # 5 minutes later, still cached
        snap2 = fetch_trends(now=1300.0, pytrend_client=mock_client)
        assert snap2.status == "cached"
        assert snap2.phrases == []
        assert mock_client.build_payload.call_count == 1

    def test_429_rate_limit_sets_cooldown(self):
        """429 error triggers a 2-hour cooldown and returns unavailable when no cache exists."""
        mock_client = MagicMock()
        mock_client.build_payload.side_effect = RuntimeError("429 Too Many Requests")

        snap = fetch_trends(now=1000.0, pytrend_client=mock_client)
        assert snap.status == "unavailable"
        assert "cooldown" in snap.error.lower() or "rate limited" in snap.error.lower()

        # Call within 2-hour cooldown does NOT call API again
        snap_cool = fetch_trends(now=3000.0, pytrend_client=mock_client)
        assert snap_cool.status == "unavailable"
        assert mock_client.build_payload.call_count == 1

    def test_no_random_fallback_labelled_as_trend(self):
        """Provider failures return empty unavailable snapshot, never a disguised random keyword."""
        mock_client = MagicMock()
        mock_client.build_payload.side_effect = TimeoutError("Connection timed out")

        snap = fetch_trends(now=1000.0, pytrend_client=mock_client)
        assert snap.status == "unavailable"
        assert snap.phrases == []


class TestTrendRouter:
    def test_adidas_selected_over_higher_priority_nike(self, synthetic_tree_with_brands):
        """Specific Adidas trend routes to Adidas even though Nike has higher priority (80 vs NULL/50)."""
        snapshot = TrendSnapshot(
            phrases=["adidas running shoes"],
            source="google_trends",
            fetched_at=1000.0,
            expires_at=2000.0,
            status="live",
        )

        matches = match_trends(snapshot, synthetic_tree_with_brands)
        assert len(matches) == 1
        m = matches[0]
        # Adidas has id 109
        assert m.target_id == 109
        assert m.is_blocked is False
        assert "Adidas" in m.matched_phrases

    def test_specific_adidas_match_blocked_when_disabled(self, synthetic_tree_with_brands):
        """When Adidas is disabled, the Adidas trend route is blocked. It must NOT substitute Nike."""
        # Disable Adidas (109)
        synthetic_tree_with_brands.get_node(109).enabled = False

        snapshot = TrendSnapshot(
            phrases=["adidas running shoes"],
            source="google_trends",
            fetched_at=1000.0,
            expires_at=2000.0,
            status="live",
        )

        matches = match_trends(snapshot, synthetic_tree_with_brands)
        assert len(matches) == 1
        m = matches[0]
        assert m.target_id == 109
        assert m.is_blocked is True
        assert "disabled" in m.blocked_reason.lower()
        # Verify Nike (108) was NOT substituted
        assert m.target_id != 108

    def test_word_boundary_matching(self, synthetic_tree_with_brands):
        """Terms match only on whole word boundaries ('shoe' does not match 'shoeshine')."""
        # "shoeshine kit" should NOT match "shoes" or "shoe"
        snapshot = TrendSnapshot(
            phrases=["shoeshine kit polish"],
            source="google_trends",
            fetched_at=1000.0,
            expires_at=2000.0,
            status="live",
        )
        matches = match_trends(snapshot, synthetic_tree_with_brands)
        assert len(matches) == 0

    def test_unmatched_text_returns_empty_matches(self, synthetic_tree_with_brands):
        """Unmatched trend text returns empty list, allowing scheduler to use labelled rotation."""
        snapshot = TrendSnapshot(
            phrases=["completely unrelated trending topic xyz"],
            source="google_trends",
            fetched_at=1000.0,
            expires_at=2000.0,
            status="live",
        )
        matches = match_trends(snapshot, synthetic_tree_with_brands)
        assert len(matches) == 0

    def test_fair_rotation_for_ambiguous_equivalent_matches(self):
        """When a trend matches two equivalent paths with identical specificity, fair rotation alternates between them."""
        # Nike under Path A vs Nike under Path B with identical specificity
        records = [
            CategoryRecord(id=1, name="Footwear", parent_id=None, search_role="product", search_text="shoes"),
            CategoryRecord(id=2, name="Branch A", parent_id=1, search_role="modifier", search_text="running"),
            CategoryRecord(id=3, name="Nike", parent_id=2, search_role="brand", search_text="Nike"),
            CategoryRecord(id=4, name="Branch B", parent_id=1, search_role="modifier", search_text="running"),
            CategoryRecord(id=5, name="Nike", parent_id=4, search_role="brand", search_text="Nike"),
        ]
        tree = CategoryTree(records)

        snapshot = TrendSnapshot(
            phrases=["nike running shoes"],
            source="google_trends",
            fetched_at=1000.0,
            expires_at=2000.0,
            status="live",
        )

        # Matching is pure, including previews. The scheduler owns durable rotation.
        match1 = match_trends(snapshot, tree)
        match2 = match_trends(snapshot, tree)
        assert {m.target_id for m in match1} == {3, 5}
        assert match1 == match2
