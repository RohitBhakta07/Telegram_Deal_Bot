"""Query construction, Unicode normalization, phrase deduplication, and candidate generation."""

from __future__ import annotations

import re
import unicodedata
from typing import List, Optional

from analyzer.category_tree import CategoryTree
from analyzer.search_models import CategoryRecord, QueryCandidate, ResolvedPath


def normalize_query(text: str) -> str:
    """Normalize Unicode (NFKC), strip, lowercase, and collapse whitespace."""
    if not text:
        return ""
    # Unicode NFKC normalization
    norm = unicodedata.normalize("NFKC", str(text))
    # Replace any whitespace sequence with single space
    norm = re.sub(r"\s+", " ", norm).strip().lower()
    return norm


def _merge_phrases_without_overlap(p1: str, p2: str) -> str:
    """Merge two phrases eliminating whole-token suffix-prefix overlaps.

    Examples:
      'nike air' + 'air max shoes' -> 'nike air max shoes'
      'running' + 'running shoes' -> 'running shoes'
      'trail running' + 'running shoes' -> 'trail running shoes'
      'nike' + 'running shoes' -> 'nike running shoes'
    """
    if not p1:
        return p2
    if not p2:
        return p1

    words1 = p1.split()
    words2 = p2.split()

    # Find longest suffix of words1 that matches prefix of words2 (case-insensitive)
    max_overlap = min(len(words1), len(words2))
    overlap_len = 0

    for k in range(max_overlap, 0, -1):
        if [w.lower() for w in words1[-k:]] == [w.lower() for w in words2[:k]]:
            overlap_len = k
            break

    if overlap_len > 0:
        merged_words = words1 + words2[overlap_len:]
    else:
        merged_words = words1 + words2

    return " ".join(merged_words)


def compose_path_query(path: List[CategoryRecord]) -> Optional[str]:
    """Compose search query from path nodes following definitive role rules:

    - group: contributes no query text
    - product: supplies product phrase; deeper product replaces broader product
    - brand: supplies brand; deeper brand replaces earlier brand
    - modifier: adds descriptive terms, preserving ancestor order
    - composition order: brand + modifiers + most-specific product phrase
    - product phrase is mandatory; brand-only or modifier-only without product is invalid.
    """
    brand_phrase: Optional[str] = None
    modifiers: List[str] = []
    product_phrase: Optional[str] = None

    for node in path:
        role = (node.search_role or "group").strip().lower()
        text = (node.search_text or node.name or "").strip()
        if not text:
            continue

        if role == "group":
            continue
        elif role == "brand":
            # Deeper brand replaces earlier brand
            brand_phrase = text
        elif role == "modifier":
            # Modifiers accumulate in ancestor order
            modifiers.append(text)
        elif role == "product":
            # Deeper product replaces broader product
            product_phrase = text

    # Mandatory product phrase check
    if not product_phrase:
        return None

    # Merge in order: brand -> modifiers -> product
    current = ""
    if brand_phrase:
        current = brand_phrase

    for mod in modifiers:
        current = _merge_phrases_without_overlap(current, mod)

    final_query = _merge_phrases_without_overlap(current, product_phrase)
    return final_query.strip()


def resolve_path(tree: CategoryTree | dict, target_id: int) -> ResolvedPath:
    """Internal contract: resolve path from root to target_id."""
    if not isinstance(tree, CategoryTree):
        tree = CategoryTree(list(tree.values()) if isinstance(tree, dict) else list(tree))
    return tree.resolve_path(target_id)


def build_queries(resolved_path: ResolvedPath) -> List[QueryCandidate]:
    """Internal contract: build list of executable QueryCandidates for a resolved path.

    - If unreachable, returns empty list.
    - If endpoint is in exact mode, returns QueryCandidate for each enabled variant.
    - If endpoint is in compose mode, builds brand + modifiers + product query.
    """
    if not resolved_path.effective_reachable or not resolved_path.path_nodes:
        return []

    target = resolved_path.path_nodes[-1]
    path_ids = [n.id for n in resolved_path.path_nodes]

    if target.query_mode == "exact":
        candidates: List[QueryCandidate] = []
        for v in target.variants:
            if v.enabled and v.query_text.strip():
                clean_text = v.query_text.strip()
                norm_text = normalize_query(clean_text)
                if norm_text:
                    candidates.append(QueryCandidate(
                        query_text=clean_text,
                        normalized_query=norm_text,
                        target_id=target.id,
                        endpoint_category_id=target.id,
                        variant_id=v.id,
                        path_ids=path_ids,
                        min_discount=resolved_path.effective_min_discount,
                        quality_weight=resolved_path.effective_quality_weight,
                        post_format=resolved_path.effective_post_format,
                        search_role=target.search_role or "product",
                    ))
        return candidates

    # Compose mode
    composed = compose_path_query(resolved_path.path_nodes)
    if not composed:
        return []

    norm_composed = normalize_query(composed)
    if not norm_composed:
        return []

    return [QueryCandidate(
        query_text=composed,
        normalized_query=norm_composed,
        target_id=target.id,
        endpoint_category_id=target.id,
        variant_id=None,
        path_ids=path_ids,
        min_discount=resolved_path.effective_min_discount,
        quality_weight=resolved_path.effective_quality_weight,
        post_format=resolved_path.effective_post_format,
        search_role=target.search_role or "product",
    )]
