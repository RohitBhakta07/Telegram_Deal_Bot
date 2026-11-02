"""Trend routing: contextual tree matching, token boundary enforcement, and specificity ranking."""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Set, Tuple

from analyzer.category_tree import CategoryTree
from analyzer.query_builder import normalize_query
from analyzer.search_models import CategoryRecord, TrendMatch, TrendSnapshot

# In-memory fair rotation state for equivalent trend disambiguation
_trend_disambiguation_counters: Dict[str, int] = {}


def _contains_word_boundary(pattern_text: str, target_phrase: str) -> bool:
    """Check if pattern_text appears in target_phrase respecting word boundaries."""
    norm_pattern = normalize_query(pattern_text)
    norm_target = normalize_query(target_phrase)
    if not norm_pattern or not norm_target:
        return False

    # Regex word-boundary match
    pattern = r"\b" + re.escape(norm_pattern) + r"\b"
    return bool(re.search(pattern, norm_target))


def _extract_tokens(text: str) -> Set[str]:
    """Extract set of normalized word tokens."""
    norm = normalize_query(text)
    return set(norm.split()) if norm else set()


def _get_node_matchable_terms(node: CategoryRecord) -> List[str]:
    """Extract all matchable phrases for a node: name, search_text, aliases, and exact variants."""
    terms = []
    if node.name:
        terms.append(node.name)
    if node.search_text and node.search_text.lower() != node.name.lower():
        terms.append(node.search_text)
    for a in node.aliases:
        if a:
            terms.append(a)
    for v in node.variants:
        if v.enabled and v.query_text:
            terms.append(v.query_text)
    return terms


def match_trends(
    snapshot: TrendSnapshot,
    tree: CategoryTree,
) -> List[TrendMatch]:
    """Match raw trend phrases against category tree using token boundaries and contextual ranking.

    Returns ranked list of TrendMatch records.
    - Strongest configured match is evaluated before checking enabled status,
      preventing disabled specific nodes from accidentally degrading into sibling searches.
    - Equivalent ties are resolved through fair rotation.
    """
    if not snapshot or snapshot.status == "unavailable" or not snapshot.phrases:
        return []

    all_nodes = list(tree.nodes.values())
    matches: List[TrendMatch] = []

    for phrase in snapshot.phrases:
        norm_phrase = normalize_query(phrase)
        if not norm_phrase:
            continue
        trend_tokens = _extract_tokens(norm_phrase)
        if not trend_tokens:
            continue

        # Find all nodes that match any part of this trend phrase
        matching_nodes_info: Dict[int, List[str]] = {}
        for node in all_nodes:
            matched_terms = []
            for term in _get_node_matchable_terms(node):
                if _contains_word_boundary(term, norm_phrase):
                    matched_terms.append(term)
            if matched_terms:
                matching_nodes_info[node.id] = matched_terms

        if not matching_nodes_info:
            continue

        # Evaluate candidate paths in tree containing matching nodes
        candidate_paths: List[Dict[str, Any]] = []

        for node_id, matched_terms in matching_nodes_info.items():
            path = tree.get_ancestor_path(node_id)
            if not path:
                continue

            # Collect all matched terms along this path
            all_path_matched_terms: List[str] = []
            covered_tokens: Set[str] = set()
            deepest_depth = 0
            longest_term_len = 0

            for depth_idx, p_node in enumerate(path):
                node_terms = matching_nodes_info.get(p_node.id, [])
                for t in node_terms:
                    all_path_matched_terms.append(t)
                    covered_tokens.update(_extract_tokens(t).intersection(trend_tokens))
                    if len(t) > longest_term_len:
                        longest_term_len = len(t)
                    if depth_idx > deepest_depth:
                        deepest_depth = depth_idx

            if not covered_tokens:
                continue

            token_coverage = len(covered_tokens)
            # Specificity tuple: (token_coverage, longest_phrase_len, deepest_depth)
            # Higher is more specific
            specificity_score = token_coverage * 1000.0 + longest_term_len * 10.0 + deepest_depth

            candidate_paths.append({
                "target_id": node_id,
                "path_nodes": path,
                "matched_phrases": all_path_matched_terms,
                "specificity_score": specificity_score,
                "token_coverage": token_coverage,
                "deepest_depth": deepest_depth,
                "longest_phrase_len": longest_term_len,
            })

        if not candidate_paths:
            continue

        # Sort candidate paths by specificity:
        # 1. token_coverage (desc)
        # 2. longest_phrase_len (desc)
        # 3. deepest_depth (desc)
        candidate_paths.sort(
            key=lambda c: (c["token_coverage"], c["longest_phrase_len"], c["deepest_depth"]),
            reverse=True,
        )

        top_score = (
            candidate_paths[0]["token_coverage"],
            candidate_paths[0]["longest_phrase_len"],
            candidate_paths[0]["deepest_depth"],
        )

        # Collect all equivalent top candidates
        top_candidates = [
            c for c in candidate_paths
            if (c["token_coverage"], c["longest_phrase_len"], c["deepest_depth"]) == top_score
        ]

        # Pure matching: persistent scheduler state owns ambiguous-match rotation.
        for chosen in top_candidates:
            # Now evaluate reachability/enabled status of the strongest match
            target_id = chosen["target_id"]
            path_nodes = chosen["path_nodes"]
            reachable, blocked_reason = tree.check_reachability(path_nodes)

            is_blocked = not reachable

            matches.append(TrendMatch(
                target_id=target_id,
                path_ids=[n.id for n in path_nodes],
                matched_phrases=list(set(chosen["matched_phrases"])),
                specificity_score=chosen["specificity_score"],
                token_coverage=chosen["token_coverage"],
                deepest_depth=chosen["deepest_depth"],
                longest_phrase_len=chosen["longest_phrase_len"],
                is_blocked=is_blocked,
                blocked_reason=blocked_reason,
            ))
    return matches
