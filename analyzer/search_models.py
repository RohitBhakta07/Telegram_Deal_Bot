"""Shared typed records and models for Dynamic Category Tree & Trend-to-Search."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, List, Optional


class SearchRole(str, Enum):
    GROUP = "group"
    PRODUCT = "product"
    BRAND = "brand"
    MODIFIER = "modifier"


class QueryMode(str, Enum):
    COMPOSE = "compose"
    EXACT = "exact"


class PostFormatMode(str, Enum):
    INHERIT = "inherit"
    EXPLICIT = "explicit"
    DEFAULT = "default"


class TaskState(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class SearchResultStatus(str, Enum):
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"


@dataclass
class QueryVariant:
    id: Optional[int]
    category_id: int
    query_text: str
    enabled: bool = True
    created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CategoryRecord:
    id: int
    name: str
    parent_id: Optional[int] = None
    enabled: bool = True
    children_enabled: bool = True
    priority_weight: Optional[int] = None  # None (effective 50) or 1-100
    search_role: str = "group"             # group, product, brand, modifier
    search_text: str = ""
    aliases: list[str] = field(default_factory=list)
    query_mode: str = "compose"            # compose, exact
    quality_priority_weight: int = 2       # historical quality formula input (1=low, 2=med, 4=high)
    min_discount: Optional[int] = None
    post_format: str = "default"           # hot_deal, mega_loot, default
    post_format_mode: str = "inherit"      # inherit, explicit, default
    variants: list[QueryVariant] = field(default_factory=list)
    keywords: str = ""                     # legacy compatibility representation

    @property
    def effective_priority_weight(self) -> int:
        """Effective priority: 50 when NULL/blank, otherwise stored 1-100."""
        if self.priority_weight is None:
            return 50
        return max(1, min(100, int(self.priority_weight)))

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["effective_priority_weight"] = self.effective_priority_weight
        return d


@dataclass
class ResolvedPath:
    target_id: int
    path_nodes: list[CategoryRecord]
    effective_reachable: bool
    blocked_reason: Optional[str] = None
    effective_min_discount: int = 60
    discount_source_id: Optional[int] = None
    effective_quality_weight: int = 2
    effective_post_format: str = "hot_deal"


@dataclass
class QueryCandidate:
    query_text: str
    normalized_query: str
    target_id: int
    endpoint_category_id: int
    variant_id: Optional[int] = None
    path_ids: list[int] = field(default_factory=list)
    min_discount: int = 60
    quality_weight: int = 2
    post_format: str = "hot_deal"
    search_role: str = "product"


@dataclass
class TrendSnapshot:
    phrases: list[str]
    source: str
    fetched_at: float
    expires_at: float
    status: str = "live"  # live | cached | unavailable
    error: Optional[str] = None


@dataclass
class TrendMatch:
    target_id: int
    path_ids: list[int]
    matched_phrases: list[str]
    specificity_score: float
    token_coverage: int
    deepest_depth: int
    longest_phrase_len: int
    is_blocked: bool = False
    blocked_reason: Optional[str] = None


@dataclass
class SearchTask:
    id: str
    query: str
    normalized_query: str
    contributor_ids: list[int]
    selected_owner_id: int
    reason: str  # trend | priority | coverage | retry
    tree_revision: int
    state: str = "pending"
    created_at: float = 0.0
    attempt_count: int = 0
    next_attempt_at: float = 0.0
    last_error: Optional[str] = None
    result_payload: Optional[dict[str, Any]] = None


@dataclass
class SearchResult:
    status: str  # success | partial | failed
    pages_attempted: int = 0
    pages_succeeded: int = 0
    qualified_count: int = 0
    enqueued_count: int = 0
    error_code: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
