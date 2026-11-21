"""Durable per-variant scheduling with atomic planning and dispatch revalidation."""
import json
import random
import time
import uuid
from analyzer.query_builder import build_queries
from analyzer.search_models import SearchTask
from analyzer.trend_router import match_trends
from database import category_repository as repo, db_manager

RETRY_DELAYS = [300.0, 900.0, 3600.0]
SIX_HOUR_COOLDOWN = 21600.0


def select_sibling_swrr(siblings, sibling_states):
    if not siblings:
        raise ValueError('Cannot select from empty siblings list')
    states = {k: dict(v) for k, v in sibling_states.items()}
    order = list(range(len(siblings)))
    random.shuffle(order)
    for idx, node in enumerate(siblings):
        states.setdefault(node.id, {'credit': 0.0, 'tie_order': order[idx], 'last_selected_at': 0.0})
        states[node.id]['credit'] += node.effective_priority_weight
    selected = max(siblings, key=lambda n: (states[n.id]['credit'], -states[n.id]['tie_order'], -n.id))
    states[selected.id]['credit'] -= sum(n.effective_priority_weight for n in siblings)
    return selected, states


def traverse_weighted_path(tree, parent_id, sibling_states_by_parent, now):
    states = {k: dict(v) for k, v in sibling_states_by_parent.items()}
    node = tree.get_node(parent_id) if parent_id is not None else None
    while node is None or node.children_enabled:
        siblings = tree.get_roots() if node is None else tree.get_children(node.id)
        siblings = [n for n in siblings if tree.resolve_path(n.id).effective_reachable]
        if not siblings:
            break
        parent = node.id if node else None
        node, states[parent] = select_sibling_swrr(siblings, states.get(parent, {}))
    return node, states


def get_coverage_fraction_accum():
    return float(db_manager.get_runtime_state('coverage_fraction_accum', '0.0'))


def set_coverage_fraction_accum(value, now):
    db_manager.set_runtime_state('coverage_fraction_accum', str(value), now=now)


def target_key(candidate):
    variant = candidate.variant_id if candidate.variant_id is not None else 'compose'
    return f'{candidate.target_id}:{variant}'


def catalog(tree):
    """Only effective endpoints participate; parents with usable children are fallbacks."""
    frontier = {}
    order = sorted(tree.nodes.values(), key=lambda n: len(tree.get_ancestor_path(n.id)), reverse=True)
    for node in order:
        resolved = tree.resolve_path(node.id)
        if not resolved.effective_reachable:
            frontier[node.id] = []
            continue
        children = []
        if node.children_enabled:
            for child in tree.get_children(node.id):
                children.extend(frontier.get(child.id, []))
        frontier[node.id] = children or build_queries(resolved)
    by_query = {}
    for root in tree.get_roots():
        for candidate in frontier.get(root.id, []):
            by_query.setdefault(candidate.normalized_query, []).append(candidate)
    return frontier, by_query


def _runtime(conn, key, default='0'):
    row = conn.execute('SELECT value FROM runtime_state WHERE key=?', (key,)).fetchone()
    return row[0] if row else default


def _save_runtime(conn, key, value, now):
    conn.execute('INSERT INTO runtime_state(key,value,updated_at) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at', (key, str(value), now))


def _context(conn, task, candidates):
    chosen = next((c for c in candidates if c.target_id == task.selected_owner_id), candidates[0])
    payload = {'target_keys': [target_key(c) for c in candidates],
               'min_discount': max(c.min_discount for c in candidates),
               'quality_weight': chosen.quality_weight, 'post_format': chosen.post_format,
               'path_ids': chosen.path_ids}
    conn.execute('INSERT INTO search_task_context(task_id,payload) VALUES(?,?) ON CONFLICT(task_id) DO UPDATE SET payload=excluded.payload', (task.id, json.dumps(payload)))


def _rows(conn, states):
    marks = ','.join('?' for _ in states)
    return [repo.get_search_task(row[0], conn=conn) for row in conn.execute(
        f'SELECT id FROM search_tasks WHERE state IN ({marks}) ORDER BY created_at,id', states).fetchall()]


def plan_batch(tree, trends, budget, now=None, preview=False):
    now = time.time() if now is None else now
    if budget <= 0 or not tree.nodes:
        return []
    conn = db_manager._get_connection()
    conn.execute('BEGIN IMMEDIATE')
    try:
        # Planning and revision must describe the same SQLite snapshot.
        tree = repo.get_category_tree(conn=conn)
        revision = repo.get_tree_revision(conn)
        frontier, queries = catalog(tree)
        attempts = {r[0]: r[1] for r in conn.execute('SELECT target_key,last_attempt_at FROM search_target_state')}
        active = _rows(conn, ['pending', 'in_progress', 'executing', 'retry_wait', 'failed'])
        pending, retries, blocked = [], [], set()
        for task in active:
            if task.normalized_query not in queries:
                if task.state not in ('completed', 'failed'):
                    repo.update_search_task_state(task.id, state='cancelled', conn=conn)
                continue
            if task.state == 'pending':
                pending.append(task)
                blocked.add(task.normalized_query)
            elif task.state == 'retry_wait':
                blocked.add(task.normalized_query)
                if task.next_attempt_at <= now:
                    retries.append(task)
            elif task.state in ('in_progress', 'executing') or (task.state == 'failed' and task.next_attempt_at > now):
                blocked.add(task.normalized_query)
        available = set(queries) - blocked
        capacity = min(budget, len(available | {t.normalized_query for t in pending + retries}))
        if not capacity:
            if preview:
                conn.rollback()
            else:
                conn.commit()
            return []
        fraction = float(_runtime(conn, 'coverage_fraction_accum')) + capacity * 0.25
        coverage = min(capacity, int(fraction))
        selected, seen = [], set()

        def add(candidate, reason, existing=None):
            key = candidate.normalized_query
            if key in seen:
                return False
            task = existing or SearchTask(str(uuid.uuid4()), candidate.query_text, key,
                                         sorted({c.target_id for c in queries[key]}), candidate.target_id,
                                         reason, revision, created_at=now, next_attempt_at=now)
            if existing:
                task.state = 'pending'
                task.reason = reason
                conn.execute("UPDATE search_tasks SET state='pending',reason=? WHERE id=?", (reason, task.id))
            else:
                repo.create_search_task(task, conn=conn)
            _context(conn, task, queries[key])
            selected.append(task)
            seen.add(key)
            available.discard(key)
            return True

        def age(candidate):
            return (attempts.get(target_key(candidate), 0), candidate.target_id, candidate.variant_id or 0)

        for task in pending:
            if len(selected) >= capacity:
                break
            add(queries[task.normalized_query][0], task.reason, task)
            if task.reason == 'coverage':
                coverage = max(0, coverage-1)
        for candidate in sorted((c for q in available for c in queries[q]), key=age):
            if coverage <= 0 or len(selected) >= capacity:
                break
            if add(candidate, 'coverage'):
                coverage -= 1
        # Never use a reserved coverage opportunity for a retry.
        # If no fresh target exists, release the unusable reservation rather
        # than permanently starving the only due retry in a one-slot batch.
        if not available:
            coverage = 0
        for task in retries:
            if len(selected) < capacity - coverage and add(queries[task.normalized_query][0], 'retry', task):
                break
        states = {pid: repo.get_sibling_state(pid, conn=conn) for pid in {n.parent_id for n in tree.nodes.values()}}

        def descend(start=None):
            node = tree.get_node(start) if start is not None else None
            while True:
                siblings = tree.get_roots() if node is None else (tree.get_children(node.id) if node.children_enabled else [])
                eligible = [n for n in siblings if any(c.normalized_query in available for c in frontier.get(n.id, []))]
                if not eligible:
                    return min((c for c in frontier.get(node.id, []) if c.normalized_query in available), key=age, default=None) if node else None
                parent = node.id if node else None
                node, states[parent] = select_sibling_swrr(eligible, states.get(parent, {}))

        matches = [m for m in match_trends(trends, tree) if not m.is_blocked] if trends else []
        if matches:
            offset = int(_runtime(conn, 'category_trend_cursor')) % len(matches)
            matches = matches[offset:] + matches[:offset]
        for match in matches:
            if len(selected) >= capacity:
                break
            candidate = descend(match.target_id)
            if candidate and add(candidate, 'trend'):
                _save_runtime(conn, 'category_trend_cursor', int(_runtime(conn, 'category_trend_cursor'))+1, now)
        while len(selected) < capacity and available:
            candidate = descend()
            if not candidate:
                break
            add(candidate, 'priority')
        if selected:
            _save_runtime(conn, 'coverage_fraction_accum', fraction-int(fraction), now)
            for parent, state in states.items():
                repo.save_sibling_state(parent, state, conn=conn)
        if preview:
            conn.rollback()
        else:
            conn.commit()
        return selected
    except Exception:
        conn.rollback()
        raise


def start_task(task_id, now=None):
    """Revalidate eligibility and atomically claim pending work just before scraping."""
    now = time.time() if now is None else now
    conn = db_manager._get_connection()
    conn.execute('BEGIN IMMEDIATE')
    try:
        task = repo.get_search_task(task_id, conn=conn)
        if not task or task.state != 'pending':
            conn.rollback()
            return None
        tree = repo.get_category_tree(conn=conn)
        _, queries = catalog(tree)
        candidates = queries.get(task.normalized_query, [])
        if not candidates:
            repo.update_search_task_state(task_id, state='cancelled', conn=conn)
            conn.commit()
            return None
        task.contributor_ids = sorted({c.target_id for c in candidates})
        if task.selected_owner_id not in task.contributor_ids:
            task.selected_owner_id = task.contributor_ids[0]
        task.tree_revision = repo.get_tree_revision(conn)
        task.attempt_count += 1
        task.state = 'in_progress'
        conn.execute("UPDATE search_tasks SET state='in_progress',attempt_count=?,tree_revision=?,selected_owner_id=?,contributor_ids=? WHERE id=?",
                     (task.attempt_count, task.tree_revision, task.selected_owner_id, json.dumps(task.contributor_ids), task.id))
        _context(conn, task, candidates)
        for candidate in candidates:
            conn.execute('INSERT INTO search_target_state(target_key,last_attempt_at) VALUES(?,?) ON CONFLICT(target_key) DO UPDATE SET last_attempt_at=excluded.last_attempt_at', (target_key(candidate), now))
        conn.commit()
        return task
    except Exception:
        conn.rollback()
        raise


def task_settings(task_id):
    row = db_manager._get_connection().execute('SELECT payload FROM search_task_context WHERE task_id=?', (task_id,)).fetchone()
    return json.loads(row[0]) if row else {}


def record_result(task_id, result, now=None):
    now = time.time() if now is None else now
    conn = db_manager._get_connection()
    conn.execute('BEGIN IMMEDIATE')
    try:
        task = repo.get_search_task(task_id, conn=conn)
        if not task or task.state not in ('in_progress', 'executing'):
            conn.rollback()
            return
        attempts = task.attempt_count
        success = result.status == 'success'
        state = 'completed' if success else ('retry_wait' if attempts <= 3 else 'failed')
        due = now if success else now + (RETRY_DELAYS[attempts-1] if attempts <= 3 else SIX_HOUR_COOLDOWN)
        repo.update_search_task_state(task_id, state=state, attempt_count=attempts, next_attempt_at=due,
                                      last_error=None if success else result.error_code, result_payload=result.to_dict(), conn=conn)
        row = conn.execute('SELECT payload FROM search_task_context WHERE task_id=?', (task_id,)).fetchone()
        payload = json.loads(row[0]) if row else {}
        for key in payload.get('target_keys', []):
            conn.execute('INSERT INTO search_target_state(target_key,last_attempt_at,last_success_at) VALUES(?,?,?) ON CONFLICT(target_key) DO UPDATE SET last_attempt_at=excluded.last_attempt_at,last_success_at=CASE WHEN ? THEN excluded.last_success_at ELSE search_target_state.last_success_at END', (key, now, now if success else 0, success))
        for cid in task.contributor_ids:
            if repo.get_category(cid, conn=conn):
                repo.record_category_attempt(cid, result.status, now=now, conn=conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        from database import engine
        if engine.is_postgres():
            conn.close()
