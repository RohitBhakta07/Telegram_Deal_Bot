"""Tests for Task 2: Category Tree iterative resolution, query composition, eligibility, and stopping rules."""

import sys
import pytest

from analyzer.category_tree import CategoryTree
from analyzer.query_builder import (
    build_queries,
    compose_path_query,
    normalize_query,
    resolve_path,
)
from analyzer.search_models import CategoryRecord, QueryVariant


@pytest.fixture
def synthetic_tree():
    """Build the required synthetic fixture with siblings:

    Fashion (group)
    ├── Shirts (product: shirts)
    └── Footwear (product: shoes)
        ├── Sandals (product: sandals)
        └── Sneakers (product: sneakers)
            └── Running (product: running shoes)
                └── Company (group)
                    ├── Nike (brand: Nike, 80)
                    ├── Adidas (brand: Adidas, NULL)
                    └── Puma (brand: Puma, 20)
    """
    records = [
        CategoryRecord(id=101, name="Fashion", parent_id=None, search_role="group", search_text="", query_mode="compose"),
        CategoryRecord(id=102, name="Shirts", parent_id=101, search_role="product", search_text="shirts", query_mode="compose"),
        CategoryRecord(id=103, name="Footwear", parent_id=101, search_role="product", search_text="shoes", query_mode="compose"),
        CategoryRecord(id=104, name="Sandals", parent_id=103, search_role="product", search_text="sandals", query_mode="compose"),
        CategoryRecord(id=105, name="Sneakers", parent_id=103, search_role="product", search_text="sneakers", query_mode="compose"),
        CategoryRecord(id=106, name="Running", parent_id=105, search_role="product", search_text="running shoes", query_mode="compose"),
        CategoryRecord(id=107, name="Company", parent_id=106, search_role="group", search_text="", query_mode="compose"),
        CategoryRecord(id=108, name="Nike", parent_id=107, priority_weight=80, search_role="brand", search_text="Nike", query_mode="compose"),
        CategoryRecord(id=109, name="Adidas", parent_id=107, priority_weight=None, search_role="brand", search_text="Adidas", query_mode="compose"),
        CategoryRecord(id=110, name="Puma", parent_id=107, priority_weight=20, search_role="brand", search_text="Puma", query_mode="compose"),
    ]
    return CategoryTree(records)


class TestQueryCompositionAndTreeResolution:
    def test_nike_produces_nike_running_shoes(self, synthetic_tree):
        """Nike endpoint composes: brand (Nike) + deepest product (running shoes). Company contributes nothing."""
        resolved = resolve_path(synthetic_tree, 108)
        assert resolved.effective_reachable is True
        queries = build_queries(resolved)
        assert len(queries) == 1
        assert queries[0].query_text == "Nike running shoes"
        assert queries[0].normalized_query == "nike running shoes"

    def test_company_and_group_nodes_contribute_no_query_text(self, synthetic_tree):
        """Group nodes (Fashion, Company) must never appear in final queries."""
        resolved = resolve_path(synthetic_tree, 108)
        q = build_queries(resolved)[0].query_text
        assert "Fashion" not in q
        assert "Company" not in q
        assert "Footwear" not in q

    def test_modifiers_and_product_replacement(self):
        """Deeper product replaces broader product phrase, and modifiers accumulate in ancestor order."""
        records = [
            CategoryRecord(id=1, name="Sports", search_role="group"),
            CategoryRecord(id=2, name="Footwear", parent_id=1, search_role="product", search_text="shoes"),
            CategoryRecord(id=3, name="Trail", parent_id=2, search_role="modifier", search_text="trail"),
            CategoryRecord(id=4, name="Waterproof", parent_id=3, search_role="modifier", search_text="waterproof"),
            CategoryRecord(id=5, name="Running", parent_id=4, search_role="product", search_text="running shoes"),
            CategoryRecord(id=6, name="Asics", parent_id=5, search_role="brand", search_text="Asics"),
        ]
        tree = CategoryTree(records)
        resolved = resolve_path(tree, 6)
        queries = build_queries(resolved)
        assert len(queries) == 1
        # Brand (Asics) + modifiers (trail, waterproof) + deepest product (running shoes)
        assert queries[0].query_text == "Asics trail waterproof running shoes"

    def test_parent_only_mode_stops_child_traversal(self, synthetic_tree):
        """When children_enabled is OFF, descendants are unreachable and parent usable query is used."""
        # Turn children_enabled OFF on Footwear
        synthetic_tree.get_node(103).children_enabled = False

        # Attempting to resolve Nike (108) is blocked
        resolved_nike = resolve_path(synthetic_tree, 108)
        assert resolved_nike.effective_reachable is False
        assert "children traversal disabled" in resolved_nike.blocked_reason
        assert build_queries(resolved_nike) == []

        # Resolving Footwear itself succeeds with parent query
        resolved_footwear = resolve_path(synthetic_tree, 103)
        assert resolved_footwear.effective_reachable is True
        queries_fw = build_queries(resolved_footwear)
        assert len(queries_fw) == 1
        assert queries_fw[0].query_text == "shoes"

    def test_disabled_ancestor_prevents_descendant_access(self, synthetic_tree):
        """Disabling an ancestor node blocks all its descendants from search."""
        synthetic_tree.get_node(105).enabled = False  # Disable Sneakers

        resolved = resolve_path(synthetic_tree, 108)
        assert resolved.effective_reachable is False
        assert "disabled" in resolved.blocked_reason
        assert build_queries(resolved) == []

        # Sibling branch (Sandals 104) remains reachable because Footwear is enabled
        resolved_sandals = resolve_path(synthetic_tree, 104)
        assert resolved_sandals.effective_reachable is True
        assert build_queries(resolved_sandals)[0].query_text == "sandals"

    def test_exact_variants_and_all_disabled_variants(self):
        """Exact query mode generates candidates only for enabled variants."""
        v1 = QueryVariant(id=1, category_id=201, query_text="mechanical keyboard", enabled=True)
        v2 = QueryVariant(id=2, category_id=201, query_text="rgb keyboard", enabled=False)

        cat = CategoryRecord(
            id=201, name="Keyboards", query_mode="exact", search_role="product",
            variants=[v1, v2]
        )
        tree = CategoryTree([cat])
        resolved = resolve_path(tree, 201)
        queries = build_queries(resolved)

        assert len(queries) == 1
        assert queries[0].query_text == "mechanical keyboard"
        assert queries[0].variant_id == 1

        # Disable all variants
        v1.enabled = False
        queries_none = build_queries(tree.resolve_path(201))
        assert queries_none == []

    def test_brand_only_generated_queries_rejected(self):
        """A generated query without a product phrase is invalid."""
        records = [
            CategoryRecord(id=1, name="Fashion", search_role="group"),
            CategoryRecord(id=2, name="Luxury", parent_id=1, search_role="group"),
            CategoryRecord(id=3, name="Gucci", parent_id=2, search_role="brand", search_text="Gucci"),
        ]
        tree = CategoryTree(records)
        resolved = resolve_path(tree, 3)
        assert resolved.effective_reachable is True
        # No product phrase anywhere in path
        assert compose_path_query(resolved.path_nodes) is None
        assert build_queries(resolved) == []

    def test_deep_tree_resolves_without_recursion_failure(self):
        """Arbitrary depth tree resolves iteratively exceeding Python's default recursion limit."""
        depth = sys.getrecursionlimit() + 200  # e.g. 1200 nodes
        records = [CategoryRecord(id=0, name="Root", search_role="product", search_text="root product")]
        for i in range(1, depth):
            records.append(CategoryRecord(
                id=i,
                name=f"Level_{i}",
                parent_id=i - 1,
                search_role="group",
                search_text="",
            ))
        # Leaf has brand
        records.append(CategoryRecord(
            id=depth,
            name="DeepLeaf",
            parent_id=depth - 1,
            search_role="brand",
            search_text="DeepBrand",
        ))

        tree = CategoryTree(records)
        # Must resolve iteratively without RecursionError
        path = tree.get_ancestor_path(depth)
        assert len(path) == depth + 1

        resolved = tree.resolve_path(depth)
        assert resolved.effective_reachable is True
        queries = build_queries(resolved)
        assert len(queries) == 1
        assert queries[0].query_text == "DeepBrand root product"

    def test_fallback_nearest_reachable_usable_ancestor(self, synthetic_tree):
        """If a child is blocked or lacks a query, fallback stops at the nearest reachable usable ancestor without crossing disabled boundaries."""
        # 1. Normal fallback from Adidas (109)
        # Immediate parent is Company (107). Company's path has Running (106, product: running shoes),
        # so Company has a usable query (running shoes).
        fallback = synthetic_tree.find_nearest_reachable_usable_ancestor(109)
        assert fallback == 107  # Immediate parent with usable inherited product query

        # 2. If Company (107) is disabled, fallback from 109 cannot cross disabled boundary
        synthetic_tree.get_node(107).enabled = False
        fallback_blocked = synthetic_tree.find_nearest_reachable_usable_ancestor(109)
        assert fallback_blocked is None  # Cannot cross disabled boundary

        # 3. If Sneakers (105) is disabled, fallback from Running (106) cannot cross 105
        synthetic_tree.get_node(105).enabled = False
        fallback_from_running = synthetic_tree.find_nearest_reachable_usable_ancestor(106)
        assert fallback_from_running is None  # Cannot cross disabled Sneakers
