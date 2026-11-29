"""Category Tree repository: tree CRUD, query variants, revisioning, sibling state, and task persistence."""

from __future__ import annotations

import json
import sqlite3
import time
import re
import unicodedata
from typing import Any, Dict, List, Optional, Set, Tuple

from analyzer.search_models import (
    CategoryRecord,
    QueryVariant,
    SearchResult,
    SearchTask,
)
from database import db_manager, engine


class CategoryValidationError(ValueError):
    """Raised when category operations violate tree constraints (cycles, missing parents, invalid weights)."""
    pass


class StaleRevisionError(ValueError):
    """Raised when concurrent edits detect an outdated tree revision."""
    pass


def normalized_name(value):
    return ' '.join(unicodedata.normalize('NFKC', str(value)).casefold().split())


def split_keywords(text):
    """Comma/newline delimiters only: spaces belong to the phrase."""
    result, seen = [], set()
    for part in re.split(r'[,\r\n]+', text or ''):
        cleaned = ' '.join(part.split())
        key = normalized_name(cleaned)
        if key and key not in seen:
            seen.add(key)
            result.append(cleaned)
    return result


def validate_discount(value):
    if value is None or value == '':
        return None
    if isinstance(value, bool) or not re.fullmatch(r'\d+', str(value)):
        raise CategoryValidationError('Discount must be an integer from 0 to 100 or Default.')
    number = int(value)
    if not 0 <= number <= 100:
        raise CategoryValidationError('Discount must be between 0 and 100.')
    return number


def sync_query_variants(category_id, variants, conn=None):
    """Replace an editor's variant list while preserving retained IDs and flags."""
    c, external = _get_conn(conn)
    try:
        if not external:
            c.execute('BEGIN IMMEDIATE')
        old = {v.id: v for v in get_query_variants(category_id, conn=c)}
        by_text = {normalized_name(v.query_text): v for v in old.values()}
        retained, seen = set(), set()
        for item in variants:
            text = ' '.join(str(item.get('query_text', '')).split())
            key = normalized_name(text)
            if not key or key in seen:
                continue
            seen.add(key)
            ident = item.get('id')
            if ident is not None and ident not in old:
                raise CategoryValidationError('Query variant does not belong to this node.')
            previous = old.get(ident) if ident is not None else by_text.get(key)
            enabled = item.get('enabled', previous.enabled if previous else True)
            if not isinstance(enabled, bool):
                raise CategoryValidationError('Variant enabled must be true or false.')
            if previous and previous.id not in retained:
                ident = previous.id
                c.execute('UPDATE category_query_variants SET query_text=?, enabled=? WHERE id=?',
                          (text, int(enabled), ident))
            else:
                cur_v = c.cursor()
                cur_v.execute('INSERT INTO category_query_variants(category_id,query_text,enabled,created_at) VALUES(?,?,?,?) RETURNING id',
                              (category_id, text, int(enabled), time.time()))
                row_v = cur_v.fetchone()
                ident = row_v[0] if row_v else getattr(cur_v, "lastrowid", None)
            retained.add(ident)
        for ident in old.keys() - retained:
            c.execute('DELETE FROM category_query_variants WHERE id=?', (ident,))
        c.execute('UPDATE categories SET keywords=? WHERE id=?',
                  (', '.join(v.query_text for v in get_query_variants(category_id, conn=c)), category_id))
        increment_tree_revision(c)
        if not external:
            c.commit()
    except Exception:
        if not external:
            c.rollback()
        raise


def _get_conn(conn: Optional[sqlite3.Connection] = None) -> Tuple[sqlite3.Connection, bool]:
    """Return connection and flag indicating if caller provided it."""
    if conn is not None:
        return conn, True
    return db_manager._get_connection(), False


def _close_conn(c, is_external: bool) -> None:
    """Close connection if opened locally in PostgreSQL mode."""
    if not is_external and engine.is_postgres():
        try:
            c.close()
        except Exception:
            pass


# =========================================================================
# TREE REVISION MANAGEMENT
# =========================================================================

def get_tree_revision(conn: Optional[sqlite3.Connection] = None) -> int:
    """Return current tree revision as integer."""
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        cur.execute("SELECT value FROM tree_metadata WHERE key = 'revision'")
        row = cur.fetchone()
        if not row:
            now = time.time()
            cur.execute("""
                INSERT INTO tree_metadata (key, value, updated_at)
                VALUES ('revision', '1', ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = '1',
                    updated_at = excluded.updated_at
            """, (now,))
            if not is_external:
                c.commit()
            return 1
        return int(row[0])
    finally:
        _close_conn(c, is_external)


def increment_tree_revision(conn: Optional[sqlite3.Connection] = None) -> int:
    """Atomically increment and return new tree revision."""
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        now = time.time()
        cur.execute("""
            INSERT INTO tree_metadata (key, value, updated_at)
            VALUES ('revision', '1', ?)
            ON CONFLICT(key) DO UPDATE SET
                value = CAST(CAST(tree_metadata.value AS INTEGER) + 1 AS TEXT),
                updated_at = excluded.updated_at
        """, (now,))
        cur.execute("SELECT value FROM tree_metadata WHERE key = 'revision'")
        new_rev = int(cur.fetchone()[0])
        if not is_external:
            c.commit()
        return new_rev
    finally:
        _close_conn(c, is_external)


def _check_revision_or_raise(c: sqlite3.Connection, expected_revision: Optional[int]):
    """Validate expected revision if supplied."""
    if expected_revision is not None:
        curr = get_tree_revision(c)
        if curr != expected_revision:
            raise StaleRevisionError(
                f"Tree revision conflict: expected revision {expected_revision}, but current revision is {curr}."
            )


# =========================================================================
# TREE INTEGRITY & VALIDATION HELPERS
# =========================================================================

def _validate_priority_weight(priority_weight: Optional[int]) -> Optional[int]:
    """Validate priority_weight is None or integer 1-100."""
    if priority_weight is None or priority_weight == "":
        return None
    try:
        if isinstance(priority_weight, bool) or not re.fullmatch(r"\d+", str(priority_weight)):
            raise ValueError("not an integer")
        val = int(priority_weight)
    except (ValueError, TypeError):
        raise CategoryValidationError(f"Priority weight must be an integer 1-100 or None, got {priority_weight!r}")
    if val < 1 or val > 100:
        raise CategoryValidationError(f"Priority weight must be between 1 and 100, got {val}")
    return val


def _validate_search_role(role: str) -> str:
    valid = {"group", "product", "brand", "modifier"}
    r = (role or "group").strip().lower()
    if r not in valid:
        raise CategoryValidationError(f"Invalid search role {role!r}. Must be one of {valid}")
    return r


def _validate_query_mode(mode: str) -> str:
    valid = {"compose", "exact"}
    m = (mode or "compose").strip().lower()
    if m not in valid:
        raise CategoryValidationError(f"Invalid query mode {mode!r}. Must be one of {valid}")
    return m


def _validate_post_format_mode(mode: str) -> str:
    valid = {"inherit", "explicit", "default"}
    m = (mode or "inherit").strip().lower()
    if m not in valid:
        raise CategoryValidationError(f"Invalid post format mode {mode!r}. Must be one of {valid}")
    return m


def _check_parent_and_cycles(c: sqlite3.Connection, cat_id: Optional[int], new_parent_id: Optional[int]):
    """Ensure parent exists, not self-parenting, and no cycles created."""
    if new_parent_id is None:
        return

    if cat_id is not None and new_parent_id == cat_id:
        raise CategoryValidationError(f"Category {cat_id} cannot be its own parent.")

    cur = c.cursor()
    cur.execute("SELECT id, parent_id FROM categories WHERE id = ?", (new_parent_id,))
    row = cur.fetchone()
    if not row:
        raise CategoryValidationError(f"Parent category with id {new_parent_id} does not exist.")

    # Cycle detection: walk upward from new_parent_id
    if cat_id is not None:
        visited = {cat_id}
        curr = new_parent_id
        while curr is not None:
            if curr in visited:
                raise CategoryValidationError(
                    f"Cycle detected: category {cat_id} cannot have descendant {new_parent_id} as its parent."
                )
            visited.add(curr)
            cur.execute("SELECT parent_id FROM categories WHERE id = ?", (curr,))
            parent_row = cur.fetchone()
            curr = parent_row[0] if parent_row else None


# =========================================================================
# CATEGORY CRUD OPERATIONS
# =========================================================================

def add_category(
    name: str,
    parent_id: Optional[int] = None,
    priority_weight: Optional[int] = None,
    search_role: str = "group",
    search_text: str = "",
    aliases: Optional[List[str] | str] = None,
    query_mode: str = "compose",
    min_discount: Optional[int] = None,
    post_format: str = "default",
    post_format_mode: str = "inherit",
    quality_priority_weight: Optional[int] = None,
    enabled: bool = True,
    children_enabled: bool = True,
    keywords: str = "",
    variants: Optional[List[str]] = None,
    expected_revision: Optional[int] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> int:
    """Add a new category node to the tree with validation and revision bump."""
    name_clean = (name or "").strip()
    if not name_clean:
        raise CategoryValidationError("Category name cannot be empty.")

    prio_val = _validate_priority_weight(priority_weight)
    role_val = _validate_search_role(search_role)
    qmode_val = _validate_query_mode(query_mode)
    pf_mode_val = _validate_post_format_mode(post_format_mode)

    # Search text default: if role is not group and search_text is empty, prefill from name
    stext = (search_text or "").strip()
    if not stext and role_val != "group":
        stext = name_clean

    # Aliases
    if isinstance(aliases, str):
        try:
            aliases_list = json.loads(aliases)
            if not isinstance(aliases_list, list):
                aliases_list = [a.strip() for a in aliases.split(",") if a.strip()]
        except Exception:
            aliases_list = [a.strip() for a in aliases.split(",") if a.strip()]
    elif isinstance(aliases, list):
        aliases_list = [str(a).strip() for a in aliases if str(a).strip()]
    else:
        aliases_list = []
    aliases_json = json.dumps(aliases_list)

    c, is_external = _get_conn(conn)
    try:
        if not is_external:
            c.execute("BEGIN IMMEDIATE")
        _check_revision_or_raise(c, expected_revision)
        _check_parent_and_cycles(c, None, parent_id)

        # Quality priority weight fallback: inherit from parent or default to 2
        q_weight = quality_priority_weight
        if q_weight is None:
            if parent_id is not None:
                cur = c.cursor()
                cur.execute("SELECT quality_priority_weight FROM categories WHERE id = ?", (parent_id,))
                p_row = cur.fetchone()
                q_weight = p_row[0] if p_row else 2
            else:
                q_weight = 2

        cur = c.cursor()
        cur.execute("""
            INSERT INTO categories (
                name, keywords, min_discount, priority, post_format,
                parent_id, enabled, children_enabled, priority_weight,
                search_role, search_text, aliases, query_mode,
                quality_priority_weight, post_format_mode
            ) VALUES (?, ?, ?, 'MEDIUM', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            RETURNING id
        """, (
            name_clean, keywords, validate_discount(min_discount), post_format,
            parent_id, 1 if enabled else 0, 1 if children_enabled else 0,
            prio_val, role_val, stext, aliases_json, qmode_val,
            int(q_weight), pf_mode_val
        ))
        row = cur.fetchone()
        new_id = row[0] if row else getattr(cur, "lastrowid", None)

        if variants is None and keywords:
            variants = split_keywords(keywords)
        # Insert variants if provided
        now = time.time()
        if variants:
            seen = set()
            for v in variants:
                v_clean = str(v).strip()
                if v_clean and v_clean.lower() not in seen:
                    seen.add(v_clean.lower())
                    cur.execute("""
                        INSERT INTO category_query_variants (category_id, query_text, enabled, created_at)
                        VALUES (?, ?, 1, ?)
                    """, (new_id, v_clean, now))

        increment_tree_revision(c)
        if not is_external:
            c.commit()
        return new_id
    except Exception:
        if not is_external:
            c.rollback()
        raise
    finally:
        _close_conn(c, is_external)


def add_categories_batch(
    names: List[str],
    parent_id: Optional[int] = None,
    search_role: Optional[str] = None,
    priority_weight: Optional[int] = None,
    min_discount: Optional[int] = None,
    post_format: str = "default",
    post_format_mode: str = "inherit",
    quality_priority_weight: Optional[int] = None,
    enabled: bool = True,
    children_enabled: Optional[bool] = None,
    expected_revision: Optional[int] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> List[int]:
    """Add multiple category nodes under parent_id in a single atomic transaction.

    Performs pre-validation (parent existence, cycle checks, sibling deduplication)
    once for the entire batch, pipelining inserts and bumping tree revision only once.
    """
    clean_names: List[str] = []
    seen: Set[str] = set()
    for raw_name in names:
        cname = (raw_name or "").strip()
        if cname:
            key = normalized_name(cname)
            if key and key not in seen:
                seen.add(key)
                clean_names.append(cname[:120])
        if len(clean_names) >= 100:
            break

    if not clean_names:
        return []

    if search_role is None:
        search_role = "modifier" if parent_id is not None else "group"
    if children_enabled is None:
        children_enabled = False if parent_id is not None else True

    prio_val = _validate_priority_weight(priority_weight)
    role_val = _validate_search_role(search_role)
    pf_mode_val = _validate_post_format_mode(post_format_mode)
    disc_val = validate_discount(min_discount)

    c, is_external = _get_conn(conn)
    try:
        if not is_external:
            c.execute("BEGIN IMMEDIATE")
        _check_revision_or_raise(c, expected_revision)
        _check_parent_and_cycles(c, None, parent_id)

        # Quality priority weight fallback: inherit from parent or default to 2
        q_weight = quality_priority_weight
        cur = c.cursor()
        if q_weight is None:
            if parent_id is not None:
                cur.execute("SELECT quality_priority_weight FROM categories WHERE id = ?", (parent_id,))
                p_row = cur.fetchone()
                q_weight = p_row[0] if p_row else 2
            else:
                q_weight = 2

        # Check existing siblings once
        if parent_id is None:
            cur.execute("SELECT name FROM categories WHERE parent_id IS NULL")
        else:
            cur.execute("SELECT name FROM categories WHERE parent_id = ?", (parent_id,))
        existing_sibling_keys = {normalized_name(r[0]) for r in cur.fetchall()}

        to_insert = [n for n in clean_names if normalized_name(n) not in existing_sibling_keys]
        if not to_insert:
            if not is_external:
                c.commit()
            return []

        added_ids: List[int] = []
        aliases_json = json.dumps([])
        for name_clean in to_insert:
            stext = name_clean if role_val != "group" else ""
            cur.execute("""
                INSERT INTO categories (
                    name, keywords, min_discount, priority, post_format,
                    parent_id, enabled, children_enabled, priority_weight,
                    search_role, search_text, aliases, query_mode,
                    quality_priority_weight, post_format_mode
                ) VALUES (?, ?, ?, 'MEDIUM', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING id
            """, (
                name_clean, "", disc_val, post_format,
                parent_id, 1 if enabled else 0, 1 if children_enabled else 0,
                prio_val, role_val, stext, aliases_json, "compose",
                int(q_weight), pf_mode_val
            ))
            row = cur.fetchone()
            new_id = row[0] if row else getattr(cur, "lastrowid", None)
            if new_id is not None:
                added_ids.append(new_id)

        increment_tree_revision(c)
        try:
            from database.cache import get_fast_cache
            get_fast_cache().invalidate_categories()
        except Exception:
            pass
        if not is_external:
            c.commit()
        return added_ids
    except Exception:
        if not is_external:
            c.rollback()
        raise
    finally:
        _close_conn(c, is_external)


def update_category(
    cat_id: int,
    name: Optional[str] = None,
    parent_id: Any = ...,
    priority_weight: Any = ...,
    search_role: Optional[str] = None,
    search_text: Optional[str] = None,
    aliases: Optional[List[str] | str] = None,
    query_mode: Optional[str] = None,
    min_discount: Any = ...,
    post_format: Optional[str] = None,
    post_format_mode: Optional[str] = None,
    quality_priority_weight: Optional[int] = None,
    enabled: Optional[bool] = None,
    children_enabled: Optional[bool] = None,
    keywords: Optional[str] = None,
    expected_revision: Optional[int] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> bool:
    """Update category fields, validating constraints and bumping tree revision."""
    c, is_external = _get_conn(conn)
    try:
        if not is_external:
            c.execute("BEGIN IMMEDIATE")
        _check_revision_or_raise(c, expected_revision)
        cur = c.cursor()
        cur.execute("SELECT id, parent_id, priority_weight, search_role, search_text, query_mode FROM categories WHERE id = ?", (cat_id,))
        existing = cur.fetchone()
        if not existing:
            raise CategoryValidationError(f"Category with id {cat_id} not found.")

        updates = []
        params = []

        if name is not None:
            n_clean = name.strip()
            if not n_clean:
                raise CategoryValidationError("Category name cannot be empty.")
            updates.append("name = ?")
            params.append(n_clean)

        if parent_id is not ...:
            _check_parent_and_cycles(c, cat_id, parent_id)
            updates.append("parent_id = ?")
            params.append(parent_id)
            # Reset sibling states for both old parent and new parent
            old_parent = existing[1]
            reset_sibling_state(old_parent, conn=c)
            reset_sibling_state(parent_id, conn=c)

        if priority_weight is not ...:
            prio_val = _validate_priority_weight(priority_weight)
            updates.append("priority_weight = ?")
            params.append(prio_val)
            # Reset sibling state for this node's siblings because weight changed
            parent_for_siblings = parent_id if parent_id is not ... else existing[1]
            reset_sibling_state(parent_for_siblings, conn=c)

        if search_role is not None:
            role_val = _validate_search_role(search_role)
            updates.append("search_role = ?")
            params.append(role_val)

        if search_text is not None:
            updates.append("search_text = ?")
            params.append(search_text.strip())

        if aliases is not None:
            if isinstance(aliases, str):
                try:
                    aliases_list = json.loads(aliases)
                    if not isinstance(aliases_list, list):
                        aliases_list = [a.strip() for a in aliases.split(",") if a.strip()]
                except Exception:
                    aliases_list = [a.strip() for a in aliases.split(",") if a.strip()]
            elif isinstance(aliases, list):
                aliases_list = [str(a).strip() for a in aliases if str(a).strip()]
            else:
                aliases_list = []
            updates.append("aliases = ?")
            params.append(json.dumps(aliases_list))

        if query_mode is not None:
            qmode_val = _validate_query_mode(query_mode)
            updates.append("query_mode = ?")
            params.append(qmode_val)

        if min_discount is not ...:
            updates.append("min_discount = ?")
            params.append(validate_discount(min_discount))

        if post_format is not None:
            updates.append("post_format = ?")
            params.append(post_format.strip().lower())

        if post_format_mode is not None:
            pf_mode_val = _validate_post_format_mode(post_format_mode)
            updates.append("post_format_mode = ?")
            params.append(pf_mode_val)

        if quality_priority_weight is not None:
            updates.append("quality_priority_weight = ?")
            params.append(int(quality_priority_weight))

        if enabled is not None:
            updates.append("enabled = ?")
            params.append(1 if enabled else 0)
            parent_for_siblings = parent_id if parent_id is not ... else existing[1]
            reset_sibling_state(parent_for_siblings, conn=c)

        if children_enabled is not None:
            updates.append("children_enabled = ?")
            params.append(1 if children_enabled else 0)

        if keywords is not None:
            updates.append("keywords = ?")
            params.append(keywords)

        if not updates:
            if not is_external:
                c.commit()
            return True

        sql = f"UPDATE categories SET {', '.join(updates)} WHERE id = ?"
        params.append(cat_id)
        cur.execute(sql, params)
        if keywords is not None:
            sync_query_variants(cat_id, [{"query_text": t} for t in split_keywords(keywords)], conn=c)

        increment_tree_revision(c)
        if not is_external:
            c.commit()
        return True
    except Exception:
        if not is_external:
            c.rollback()
        raise


def delete_category(
    cat_id: int,
    delete_subtree: bool = True,
    expected_revision: Optional[int] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> bool:
    """Delete a category. If delete_subtree is True, removes all descendants iteratively."""
    c, is_external = _get_conn(conn)
    try:
        if not is_external:
            c.execute("BEGIN IMMEDIATE")
        _check_revision_or_raise(c, expected_revision)
        cur = c.cursor()
        cur.execute("SELECT id, parent_id FROM categories WHERE id = ?", (cat_id,))
        row = cur.fetchone()
        if not row:
            if not is_external:
                c.commit()
            return False
        parent_id = row[1]

        if delete_subtree:
            # Iterative descendant collection (no recursion depth limits)
            to_delete = [cat_id]
            queue = [cat_id]
            while queue:
                current_id = queue.pop(0)
                cur.execute("SELECT id FROM categories WHERE parent_id = ?", (current_id,))
                child_rows = cur.fetchall()
                for cr in child_rows:
                    cid = cr[0]
                    to_delete.append(cid)
                    queue.append(cid)

            # Delete query variants, sibling states, attempt states, and categories
            for cid in to_delete:
                cur.execute("DELETE FROM category_query_variants WHERE category_id = ?", (cid,))
                cur.execute("DELETE FROM category_sibling_state WHERE category_id = ?", (cid,))
                cur.execute("DELETE FROM category_attempt_state WHERE category_id = ?", (cid,))
                cur.execute("DELETE FROM categories WHERE id = ?", (cid,))
        else:
            # Reparent direct children to parent_id
            cur.execute("UPDATE categories SET parent_id = ? WHERE parent_id = ?", (parent_id, cat_id))
            cur.execute("DELETE FROM category_query_variants WHERE category_id = ?", (cat_id,))
            cur.execute("DELETE FROM category_sibling_state WHERE category_id = ?", (cat_id,))
            cur.execute("DELETE FROM category_attempt_state WHERE category_id = ?", (cat_id,))
            cur.execute("DELETE FROM categories WHERE id = ?", (cat_id,))

        reset_sibling_state(parent_id, conn=c)
        increment_tree_revision(c)
        if not is_external:
            c.commit()
        return True
    except Exception:
        if not is_external:
            c.rollback()
        raise


def set_enabled(
    cat_id: int,
    enabled: bool,
    expected_revision: Optional[int] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> bool:
    """Toggle branch enabled control."""
    return update_category(cat_id, enabled=enabled, expected_revision=expected_revision, conn=conn)


def set_children_enabled(
    cat_id: int,
    children_enabled: bool,
    expected_revision: Optional[int] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> bool:
    """Toggle children traversal control."""
    return update_category(cat_id, children_enabled=children_enabled, expected_revision=expected_revision, conn=conn)


def move_category(
    cat_id: int,
    new_parent_id: Optional[int],
    expected_revision: Optional[int] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> bool:
    """Move category to a new parent node."""
    return update_category(cat_id, parent_id=new_parent_id, expected_revision=expected_revision, conn=conn)


def get_category(cat_id: int, conn: Optional[sqlite3.Connection] = None) -> Optional[CategoryRecord]:
    """Retrieve category by id with attached query variants."""
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        cur.execute("""
            SELECT id, name, parent_id, enabled, children_enabled, priority_weight,
                   search_role, search_text, aliases, query_mode, quality_priority_weight,
                   min_discount, post_format, post_format_mode, keywords
            FROM categories WHERE id = ?
        """, (cat_id,))
        row = cur.fetchone()
        if not row:
            return None

        # Fetch variants
        cur.execute("""
            SELECT id, category_id, query_text, enabled, created_at
            FROM category_query_variants WHERE category_id = ? ORDER BY id
        """, (cat_id,))
        v_rows = cur.fetchall()
        variants = [
            QueryVariant(id=v[0], category_id=v[1], query_text=v[2], enabled=bool(v[3]), created_at=v[4])
            for v in v_rows
        ]

        try:
            aliases_list = json.loads(row[8]) if row[8] else []
        except Exception:
            aliases_list = []

        return CategoryRecord(
            id=row[0],
            name=row[1],
            parent_id=row[2],
            enabled=bool(row[3]),
            children_enabled=bool(row[4]),
            priority_weight=row[5],
            search_role=row[6] or "group",
            search_text=row[7] or "",
            aliases=aliases_list,
            query_mode=row[9] or "compose",
            quality_priority_weight=row[10] if row[10] is not None else 2,
            min_discount=row[11],
            post_format=row[12] or "default",
            post_format_mode=row[13] or "inherit",
            variants=variants,
            keywords=row[14] or "",
        )
    finally:
        _close_conn(c, is_external)


def get_all_categories(conn: Optional[sqlite3.Connection] = None) -> List[CategoryRecord]:
    """Retrieve all categories with variants attached in deterministic order."""
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        cur.execute("""
            SELECT id, name, parent_id, enabled, children_enabled, priority_weight,
                   search_role, search_text, aliases, query_mode, quality_priority_weight,
                   min_discount, post_format, post_format_mode, keywords
            FROM categories ORDER BY id ASC
        """)
        cat_rows = cur.fetchall()

        cur.execute("""
            SELECT id, category_id, query_text, enabled, created_at
            FROM category_query_variants ORDER BY id ASC
        """)
        var_rows = cur.fetchall()
        var_map: Dict[int, List[QueryVariant]] = {}
        for v in var_rows:
            var_map.setdefault(v[1], []).append(
                QueryVariant(id=v[0], category_id=v[1], query_text=v[2], enabled=bool(v[3]), created_at=v[4])
            )

        result: List[CategoryRecord] = []
        for row in cat_rows:
            cat_id = row[0]
            try:
                aliases_list = json.loads(row[8]) if row[8] else []
            except Exception:
                aliases_list = []

            rec = CategoryRecord(
                id=cat_id,
                name=row[1],
                parent_id=row[2],
                enabled=bool(row[3]),
                children_enabled=bool(row[4]),
                priority_weight=row[5],
                search_role=row[6] or "group",
                search_text=row[7] or "",
                aliases=aliases_list,
                query_mode=row[9] or "compose",
                quality_priority_weight=row[10] if row[10] is not None else 2,
                min_discount=row[11],
                post_format=row[12] or "default",
                post_format_mode=row[13] or "inherit",
                variants=var_map.get(cat_id, []),
                keywords=row[14] or "",
            )
            result.append(rec)
        return result
    finally:
        _close_conn(c, is_external)


def get_categories_by_parent(parent_id: Optional[int], conn: Optional[sqlite3.Connection] = None) -> List[CategoryRecord]:
    """Return all direct child categories of a given parent."""
    all_cats = get_all_categories(conn)
    return [c for c in all_cats if c.parent_id == parent_id]


# =========================================================================
# QUERY VARIANTS CRUD
# =========================================================================

def add_query_variant(
    category_id: int,
    query_text: str,
    enabled: bool = True,
    expected_revision: Optional[int] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> int:
    """Add a query variant to an exact-mode category."""
    text_clean = (query_text or "").strip()
    if not text_clean:
        raise CategoryValidationError("Query variant text cannot be empty.")

    c, is_external = _get_conn(conn)
    try:
        if not is_external:
            c.execute("BEGIN IMMEDIATE")
        _check_revision_or_raise(c, expected_revision)
        cur = c.cursor()
        cur.execute("SELECT id FROM categories WHERE id = ?", (category_id,))
        if not cur.fetchone():
            raise CategoryValidationError(f"Category {category_id} not found.")

        now = time.time()
        cur.execute("""
            INSERT INTO category_query_variants (category_id, query_text, enabled, created_at)
            VALUES (?, ?, ?, ?)
            RETURNING id
        """, (category_id, text_clean, 1 if enabled else 0, now))
        row = cur.fetchone()
        var_id = row[0] if row else getattr(cur, "lastrowid", None)
        increment_tree_revision(c)
        if not is_external:
            c.commit()
        return var_id
    except Exception:
        if not is_external:
            c.rollback()
        raise


def update_query_variant(
    variant_id: int,
    query_text: Optional[str] = None,
    enabled: Optional[bool] = None,
    expected_revision: Optional[int] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> bool:
    """Update variant query text or enabled state."""
    c, is_external = _get_conn(conn)
    try:
        if not is_external:
            c.execute("BEGIN IMMEDIATE")
        _check_revision_or_raise(c, expected_revision)
        cur = c.cursor()
        updates = []
        params = []
        if query_text is not None:
            t = query_text.strip()
            if not t:
                raise CategoryValidationError("Query variant text cannot be empty.")
            updates.append("query_text = ?")
            params.append(t)
        if enabled is not None:
            updates.append("enabled = ?")
            params.append(1 if enabled else 0)

        if not updates:
            if not is_external:
                c.commit()
            return True

        sql = f"UPDATE category_query_variants SET {', '.join(updates)} WHERE id = ?"
        params.append(variant_id)
        cur.execute(sql, params)
        if cur.rowcount == 0:
            if not is_external:
                c.commit()
            return False

        increment_tree_revision(c)
        if not is_external:
            c.commit()
        return True
    except Exception:
        if not is_external:
            c.rollback()
        raise


def delete_query_variant(
    variant_id: int,
    expected_revision: Optional[int] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> bool:
    """Delete a query variant."""
    c, is_external = _get_conn(conn)
    try:
        if not is_external:
            c.execute("BEGIN IMMEDIATE")
        _check_revision_or_raise(c, expected_revision)
        cur = c.cursor()
        cur.execute("DELETE FROM category_query_variants WHERE id = ?", (variant_id,))
        if cur.rowcount == 0:
            if not is_external:
                c.commit()
            return False
        increment_tree_revision(c)
        if not is_external:
            c.commit()
        return True
    except Exception:
        if not is_external:
            c.rollback()
        raise


def get_query_variants(category_id: int, conn: Optional[sqlite3.Connection] = None) -> List[QueryVariant]:
    """Retrieve all query variants for a category."""
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        cur.execute("""
            SELECT id, category_id, query_text, enabled, created_at
            FROM category_query_variants WHERE category_id = ? ORDER BY id ASC
        """, (category_id,))
        rows = cur.fetchall()
        return [
            QueryVariant(id=r[0], category_id=r[1], query_text=r[2], enabled=bool(r[3]), created_at=r[4])
            for r in rows
        ]
    finally:
        _close_conn(c, is_external)


# =========================================================================
# SIBLING STATE PERSISTENCE (SMOOTH WEIGHTED ROUND-ROBIN)
# =========================================================================

def get_sibling_state(parent_id: Optional[int], conn: Optional[sqlite3.Connection] = None) -> Dict[int, Dict[str, Any]]:
    """Return sibling credits and tie-breaker order: {cat_id: {'credit': float, 'tie_order': int, 'last_selected_at': float}}."""
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        if parent_id is None:
            cur.execute("SELECT category_id, credit, tie_order, last_selected_at FROM category_sibling_state WHERE parent_id IS NULL")
        else:
            cur.execute("SELECT category_id, credit, tie_order, last_selected_at FROM category_sibling_state WHERE parent_id = ?", (parent_id,))
        rows = cur.fetchall()
        return {
            r[0]: {"credit": float(r[1]), "tie_order": int(r[2]), "last_selected_at": float(r[3])}
            for r in rows
        }
    finally:
        _close_conn(c, is_external)


def save_sibling_state(
    parent_id: Optional[int],
    states: Dict[int, Dict[str, Any]],
    conn: Optional[sqlite3.Connection] = None,
):
    """Save sibling credits and tie-breaker orders for smooth round-robin."""
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        for cat_id, data in states.items():
            credit = float(data.get("credit", 0.0))
            tie_order = int(data.get("tie_order", 0))
            last_selected = float(data.get("last_selected_at", 0.0))
            cur.execute("""
                INSERT INTO category_sibling_state (category_id, parent_id, credit, tie_order, last_selected_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(category_id) DO UPDATE SET
                    parent_id = excluded.parent_id,
                    credit = excluded.credit,
                    tie_order = excluded.tie_order,
                    last_selected_at = excluded.last_selected_at
            """, (cat_id, parent_id, credit, tie_order, last_selected))
        if not is_external:
            c.commit()
    except Exception:
        if not is_external:
            c.rollback()
        raise


def reset_sibling_state(parent_id: Optional[int], conn: Optional[sqlite3.Connection] = None):
    """Reset credits for siblings under parent_id when sibling composition or weights change."""
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        if parent_id is None:
            cur.execute("DELETE FROM category_sibling_state WHERE parent_id IS NULL")
        else:
            cur.execute("DELETE FROM category_sibling_state WHERE parent_id = ?", (parent_id,))
        if not is_external:
            c.commit()
    except Exception:
        if not is_external:
            c.rollback()
        raise


# =========================================================================
# ATTEMPT & COVERAGE STATE PERSISTENCE
# =========================================================================

def get_attempt_state(category_id: int, conn: Optional[sqlite3.Connection] = None) -> Dict[str, Any]:
    """Retrieve attempt count, last attempt timestamp, and cooldown."""
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        cur.execute("""
            SELECT last_attempt_at, attempt_count, success_count, consecutive_failures, cooldown_until
            FROM category_attempt_state WHERE category_id = ?
        """, (category_id,))
        row = cur.fetchone()
        if not row:
            return {
                "last_attempt_at": 0.0,
                "attempt_count": 0,
                "success_count": 0,
                "consecutive_failures": 0,
                "cooldown_until": 0.0,
            }
        return {
            "last_attempt_at": float(row[0]),
            "attempt_count": int(row[1]),
            "success_count": int(row[2]),
            "consecutive_failures": int(row[3]),
            "cooldown_until": float(row[4]),
        }
    finally:
        _close_conn(c, is_external)


def get_all_attempt_states(conn: Optional[sqlite3.Connection] = None) -> Dict[int, Dict[str, Any]]:
    """Retrieve attempt states for all tracked categories."""
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        cur.execute("""
            SELECT category_id, last_attempt_at, attempt_count, success_count, consecutive_failures, cooldown_until
            FROM category_attempt_state
        """)
        rows = cur.fetchall()
        return {
            r[0]: {
                "last_attempt_at": float(r[1]),
                "attempt_count": int(r[2]),
                "success_count": int(r[3]),
                "consecutive_failures": int(r[4]),
                "cooldown_until": float(r[5]),
            }
            for r in rows
        }
    finally:
        _close_conn(c, is_external)


def record_category_attempt(
    category_id: int,
    status: str,  # success | partial | failed
    now: Optional[float] = None,
    conn: Optional[sqlite3.Connection] = None,
):
    """Record search attempt outcome, updating last_attempt_at and cooldowns."""
    if now is None:
        now = time.time()
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        cur.execute("""
            SELECT attempt_count, success_count, consecutive_failures, cooldown_until
            FROM category_attempt_state WHERE category_id = ?
        """, (category_id,))
        row = cur.fetchone()

        if row:
            att_cnt = row[0] + 1
            succ_cnt = row[1] + (1 if status == "success" else 0)
            if status == "success":
                consec_fail = 0
                cooldown = 0.0
            else:
                consec_fail = row[2] + 1
                # 3 persistent failures trigger a 6-hour cooldown
                if consec_fail >= 3:
                    cooldown = now + 6 * 3600.0
                else:
                    cooldown = float(row[3])
        else:
            att_cnt = 1
            succ_cnt = 1 if status == "success" else 0
            consec_fail = 0 if status == "success" else 1
            cooldown = 0.0

        cur.execute("""
            INSERT INTO category_attempt_state (category_id, last_attempt_at, attempt_count, success_count, consecutive_failures, cooldown_until)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(category_id) DO UPDATE SET
                last_attempt_at = excluded.last_attempt_at,
                attempt_count = excluded.attempt_count,
                success_count = excluded.success_count,
                consecutive_failures = excluded.consecutive_failures,
                cooldown_until = excluded.cooldown_until
        """, (category_id, now, att_cnt, succ_cnt, consec_fail, cooldown))

        if not is_external:
            c.commit()
    except Exception:
        if not is_external:
            c.rollback()
        raise


# =========================================================================
# SEARCH TASKS PERSISTENCE
# =========================================================================

def create_search_task(task: SearchTask, conn: Optional[sqlite3.Connection] = None) -> str:
    """Persist a newly planned SearchTask."""
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        contrib_json = json.dumps(task.contributor_ids)
        res_json = json.dumps(task.result_payload) if task.result_payload else None
        cur.execute("""
            INSERT INTO search_tasks (
                id, query, normalized_query, contributor_ids, selected_owner_id,
                reason, tree_revision, state, created_at, attempt_count,
                next_attempt_at, last_error, result_payload
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            task.id, task.query, task.normalized_query, contrib_json, task.selected_owner_id,
            task.reason, task.tree_revision, task.state, task.created_at, task.attempt_count,
            task.next_attempt_at, task.last_error, res_json
        ))
        if not is_external:
            c.commit()
        return task.id
    except Exception:
        if not is_external:
            c.rollback()
        raise


def get_search_task(task_id: str, conn: Optional[sqlite3.Connection] = None) -> Optional[SearchTask]:
    """Retrieve SearchTask by durable ID."""
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        cur.execute("""
            SELECT id, query, normalized_query, contributor_ids, selected_owner_id,
                   reason, tree_revision, state, created_at, attempt_count,
                   next_attempt_at, last_error, result_payload
            FROM search_tasks WHERE id = ?
        """, (task_id,))
        row = cur.fetchone()
        if not row:
            return None

        try:
            contrib_ids = json.loads(row[3])
        except Exception:
            contrib_ids = []

        try:
            result_payload = json.loads(row[12]) if row[12] else None
        except Exception:
            result_payload = None

        return SearchTask(
            id=row[0],
            query=row[1],
            normalized_query=row[2],
            contributor_ids=contrib_ids,
            selected_owner_id=row[4],
            reason=row[5],
            tree_revision=row[6],
            state=row[7],
            created_at=row[8],
            attempt_count=row[9],
            next_attempt_at=row[10],
            last_error=row[11],
            result_payload=result_payload,
        )
    finally:
        _close_conn(c, is_external)


def get_due_search_tasks(now: float, limit: int = 10, conn: Optional[sqlite3.Connection] = None) -> List[SearchTask]:
    """Retrieve runnable due retry tasks ordered by next_attempt_at."""
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        cur.execute("""
            SELECT id, query, normalized_query, contributor_ids, selected_owner_id,
                   reason, tree_revision, state, created_at, attempt_count,
                   next_attempt_at, last_error, result_payload
            FROM search_tasks
            WHERE state = 'retry_wait' AND next_attempt_at <= ?
            ORDER BY next_attempt_at ASC LIMIT ?
        """, (now, limit))
        rows = cur.fetchall()

        tasks = []
        for row in rows:
            try:
                contrib_ids = json.loads(row[3])
            except Exception:
                contrib_ids = []
            try:
                result_payload = json.loads(row[12]) if row[12] else None
            except Exception:
                result_payload = None

            tasks.append(SearchTask(
                id=row[0],
                query=row[1],
                normalized_query=row[2],
                contributor_ids=contrib_ids,
                selected_owner_id=row[4],
                reason=row[5],
                tree_revision=row[6],
                state=row[7],
                created_at=row[8],
                attempt_count=row[9],
                next_attempt_at=row[10],
                last_error=row[11],
                result_payload=result_payload,
            ))
        return tasks
    finally:
        _close_conn(c, is_external)


def get_all_search_tasks(limit: int = 100, conn: Optional[sqlite3.Connection] = None) -> List[SearchTask]:
    """Retrieve search tasks ordered by created_at DESC."""
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        cur.execute("""
            SELECT id, query, normalized_query, contributor_ids, selected_owner_id,
                   reason, tree_revision, state, created_at, attempt_count,
                   next_attempt_at, last_error, result_payload
            FROM search_tasks
            ORDER BY created_at DESC LIMIT ?
        """, (limit,))
        rows = cur.fetchall()

        tasks = []
        for row in rows:
            try:
                contrib_ids = json.loads(row[3])
            except Exception:
                contrib_ids = []
            try:
                result_payload = json.loads(row[12]) if row[12] else None
            except Exception:
                result_payload = None

            tasks.append(SearchTask(
                id=row[0],
                query=row[1],
                normalized_query=row[2],
                contributor_ids=contrib_ids,
                selected_owner_id=row[4],
                reason=row[5],
                tree_revision=row[6],
                state=row[7],
                created_at=row[8],
                attempt_count=row[9],
                next_attempt_at=row[10],
                last_error=row[11],
                result_payload=result_payload,
            ))
        return tasks
    finally:
        _close_conn(c, is_external)


def update_search_task_state(
    task_id: str,
    state: str,
    attempt_count: Optional[int] = None,
    next_attempt_at: Optional[float] = None,
    last_error: Optional[str] = None,
    result_payload: Optional[Dict[str, Any]] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> bool:
    """Update durable task execution status and outcome."""
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        updates = ["state = ?"]
        params: List[Any] = [state]

        if attempt_count is not None:
            updates.append("attempt_count = ?")
            params.append(attempt_count)
        if next_attempt_at is not None:
            updates.append("next_attempt_at = ?")
            params.append(next_attempt_at)
        if last_error is not None:
            updates.append("last_error = ?")
            params.append(last_error)
        if result_payload is not None:
            updates.append("result_payload = ?")
            params.append(json.dumps(result_payload))

        sql = f"UPDATE search_tasks SET {', '.join(updates)} WHERE id = ?"
        params.append(task_id)
        cur.execute(sql, params)
        if not is_external:
            c.commit()
        return cur.rowcount > 0
    except Exception:
        if not is_external:
            c.rollback()
        raise


def recover_interrupted_tasks(now: float, conn: Optional[sqlite3.Connection] = None) -> int:
    """On bot startup, reset in-progress tasks to pending (interrupted tasks are not successful)."""
    c, is_external = _get_conn(conn)
    try:
        cur = c.cursor()
        cur.execute("""
            UPDATE search_tasks
            SET state = 'pending', next_attempt_at = ?
            WHERE state IN ('in_progress', 'executing')
        """, (now,))
        count = cur.rowcount
        if not is_external:
            c.commit()
        return count
    except Exception:
        if not is_external:
            c.rollback()
        raise


def get_category_tree(conn: Optional[sqlite3.Connection] = None):
    """Return an in-memory CategoryTree constructed from current category records."""
    from analyzer.category_tree import CategoryTree
    return CategoryTree(get_all_categories(conn=conn))
