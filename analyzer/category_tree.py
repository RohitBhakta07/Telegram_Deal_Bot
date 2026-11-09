"""Category tree representation, iterative path resolution, reachability, and inherited policies."""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from analyzer.search_models import CategoryRecord, ResolvedPath


class CategoryTree:
    """In-memory tree of CategoryRecords providing iterative traversal and policy inheritance."""

    def __init__(self, categories: List[CategoryRecord]):
        self.nodes: Dict[int, CategoryRecord] = {c.id: c for c in categories}
        self.children_map: Dict[Optional[int], List[int]] = {}
        for c in categories:
            self.children_map.setdefault(c.parent_id, []).append(c.id)

    def get_node(self, cat_id: int) -> Optional[CategoryRecord]:
        return self.nodes.get(cat_id)

    def get_roots(self) -> List[CategoryRecord]:
        root_ids = self.children_map.get(None, [])
        return [self.nodes[rid] for rid in root_ids if rid in self.nodes]

    def get_children(self, parent_id: int) -> List[CategoryRecord]:
        child_ids = self.children_map.get(parent_id, [])
        return [self.nodes[cid] for cid in child_ids if cid in self.nodes]

    def get_ancestor_path(self, target_id: int) -> List[CategoryRecord]:
        """Iteratively walk parent pointers up to root, returning [root, ..., target].

        Safe for arbitrary depth (no recursion limit).
        """
        path: List[CategoryRecord] = []
        curr_id: Optional[int] = target_id
        visited = set()

        while curr_id is not None:
            if curr_id in visited:
                break
            visited.add(curr_id)
            node = self.nodes.get(curr_id)
            if not node:
                break
            path.append(node)
            curr_id = node.parent_id

        path.reverse()
        return path

    def check_reachability(self, path: List[CategoryRecord]) -> Tuple[bool, Optional[str]]:
        """Validate that all ancestors and target node are enabled and child-traversal is allowed.

        - If any node in the path has enabled=False, target is unreachable.
        - If any intermediate ancestor has children_enabled=False, target is unreachable.
        """
        if not path:
            return False, "Empty path"

        for i, node in enumerate(path):
            if not node.enabled:
                return False, f"Node '{node.name}' (id={node.id}) is disabled"

            # Intermediate ancestor with children disabled stops descent
            is_intermediate_ancestor = (i < len(path) - 1)
            if is_intermediate_ancestor and not node.children_enabled:
                return False, f"Ancestor '{node.name}' (id={node.id}) has children traversal disabled"

        return True, None

    def resolve_path(self, target_id: int) -> ResolvedPath:
        """Resolve path from root to target, computing reachability and inherited policies."""
        path = self.get_ancestor_path(target_id)
        if not path:
            return ResolvedPath(
                target_id=target_id,
                path_nodes=[],
                effective_reachable=False,
                blocked_reason=f"Target id {target_id} not found in tree",
            )

        reachable, reason = self.check_reachability(path)

        # Inherited policies
        target = path[-1]

        # Nearest explicit value (from target upward) wins; if none explicit, defaults to 60.
        eff_discount = 60
        discount_source_id = None
        for n in reversed(path):
            if n.min_discount is not None:
                eff_discount = n.min_discount
                discount_source_id = n.id
                break

        # 2. quality_priority_weight: nearest explicit quality weight
        eff_quality_weight = 2
        for n in reversed(path):
            if n.quality_priority_weight is not None:
                eff_quality_weight = n.quality_priority_weight
                break

        # 3. post_format: resolve inheritance
        eff_post_format = "default"
        if target.post_format_mode == "explicit" and target.post_format:
            eff_post_format = target.post_format
        elif target.post_format_mode == "default":
            eff_post_format = "default"
        else:  # inherit
            found = False
            for n in reversed(path[:-1]):
                if n.post_format_mode == "explicit" and n.post_format:
                    eff_post_format = n.post_format
                    found = True
                    break
                elif n.post_format_mode == "default":
                    eff_post_format = "default"
                    found = True
                    break
            if not found:
                eff_post_format = target.post_format if target.post_format != "default" else "hot_deal"

        return ResolvedPath(
            target_id=target_id,
            path_nodes=path,
            effective_reachable=reachable,
            blocked_reason=reason,
            effective_min_discount=eff_discount,
            discount_source_id=discount_source_id,
            effective_quality_weight=eff_quality_weight,
            effective_post_format=eff_post_format,
        )

    def find_nearest_reachable_usable_ancestor(self, target_id: int) -> Optional[int]:
        """Find the nearest ancestor that is reachable and has a usable query.

        Stops and does not cross any disabled boundary.
        """
        path = self.get_ancestor_path(target_id)
        if len(path) <= 1:
            return None

        # Inspect ancestors from immediate parent up to root
        for ancestor in reversed(path[:-1]):
            # Check if ancestor itself is reachable from root
            anc_path = self.get_ancestor_path(ancestor.id)
            reachable, _ = self.check_reachability(anc_path)
            if not reachable:
                # Disabled boundary hit: cannot cross
                break

            # Check if ancestor has usable query
            if ancestor.query_mode == "exact":
                has_enabled_variant = any(v.enabled and v.query_text.strip() for v in ancestor.variants)
                if has_enabled_variant:
                    return ancestor.id
            else:
                # Compose mode: check if ancestor has product phrase
                has_product = any(n.search_role == "product" and (n.search_text or n.name) for n in anc_path)
                if has_product:
                    return ancestor.id

        return None
