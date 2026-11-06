"""Authenticated, revision-checked JSON endpoints for the cascading editor."""
from flask import request, jsonify

from database import category_repository as repo, db_manager
from analyzer.query_builder import build_queries


def register_category_editor(app, login_required, csrf_required):
    def snapshot(conn=None):
        close_at_end = conn is None
        c = conn if conn is not None else db_manager._get_connection()
        try:
            tree = repo.get_category_tree(conn=c)
            nodes = []
            for node in tree.nodes.values():
                item = node.to_dict()
                path = tree.resolve_path(node.id)
                item.update(effective_min_discount=path.effective_min_discount,
                            discount_source_id=path.discount_source_id,
                            reachable=path.effective_reachable,
                            blocked_reason=path.blocked_reason,
                            preview_queries=[q.query_text for q in build_queries(path)])
                nodes.append(item)
            return {'nodes': nodes, 'revision': repo.get_tree_revision(c)}
        finally:
            if close_at_end:
                c.close()

    def mutate(operation):
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error='A JSON object is required.'), 400
        conn = db_manager._get_connection()
        try:
            conn.execute('BEGIN IMMEDIATE')
            if not isinstance(data.get('revision'), int) or isinstance(data['revision'], bool):
                raise repo.CategoryValidationError('Reload the editor to obtain its current revision.')
            repo._check_revision_or_raise(conn, data['revision'])
            result = operation(data, conn)
            state = snapshot(conn=conn)
            conn.commit()
            return jsonify(**state, **result)
        except repo.StaleRevisionError as exc:
            conn.rollback()
            return jsonify(error=str(exc)), 409
        except (repo.CategoryValidationError, ValueError, TypeError) as exc:
            conn.rollback()
            return jsonify(error=str(exc)), 400
        except Exception:
            conn.rollback()
            app.logger.exception('Category editor mutation failed')
            return jsonify(error='Unable to save the change. No changes were committed.'), 500
        finally:
            conn.close()

    @app.route('/category/editor/state')
    @login_required
    def category_editor_state():
        conn = db_manager._get_connection()
        try:
            conn.execute('BEGIN')
            result = snapshot(conn=conn)
            conn.commit()
            return jsonify(result)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @app.route('/category/editor/save', methods=['POST'])
    @login_required
    @csrf_required
    def category_editor_save():
        def operation(data, conn):
            ident = data.get('id')
            fields = {k: data[k] for k in ('name', 'parent_id', 'priority_weight', 'min_discount',
                      'search_role', 'search_text', 'query_mode', 'aliases', 'enabled',
                      'children_enabled', 'post_format', 'post_format_mode') if k in data}
            for name in ('enabled', 'children_enabled'):
                if name in fields and not isinstance(fields[name], bool):
                    raise repo.CategoryValidationError(f'{name} must be true or false.')
            if 'name' in fields and not isinstance(fields['name'], str):
                raise repo.CategoryValidationError('Name must be text.')
            old = repo.get_category(ident, conn=conn) if ident is not None else None
            if ident is not None and old is None:
                raise repo.CategoryValidationError('Category no longer exists.')
            parent = fields.get('parent_id', old.parent_id if old else None)
            name = fields.get('name', old.name if old else '')
            if any(n.id != ident and repo.normalized_name(n.name) == repo.normalized_name(name)
                   for n in repo.get_categories_by_parent(parent, conn=conn)):
                raise repo.CategoryValidationError('This parent already has a keyword with that name.')
            if old:
                repo.update_category(ident, conn=conn, **fields)
            else:
                ident = repo.add_category(conn=conn, **fields)
            if 'variants' in data:
                if not isinstance(data['variants'], list) or any(not isinstance(v, dict) for v in data['variants']):
                    raise repo.CategoryValidationError('Exact queries must be a list of query records.')
                repo.sync_query_variants(ident, data['variants'], conn=conn)
            return {'id': ident}
        return mutate(operation)

    @app.route('/category/editor/children', methods=['POST'])
    @login_required
    @csrf_required
    def category_editor_children():
        def operation(data, conn):
            parent = data.get('parent_id')
            if parent is not None and not repo.get_category(parent, conn=conn):
                raise repo.CategoryValidationError('Parent no longer exists.')
            if not isinstance(data.get('text', ''), str):
                raise repo.CategoryValidationError('Keywords must be text.')
            siblings = {repo.normalized_name(n.name): n.id for n in repo.get_categories_by_parent(parent, conn=conn)}
            added = []
            for name in repo.split_keywords(data.get('text', '')):
                key = repo.normalized_name(name)
                if key in siblings:
                    continue
                ident = repo.add_category(name, parent_id=parent,
                                          search_role='product' if parent is not None else 'group',
                                          search_text=name if parent is not None else '', conn=conn)
                siblings[key] = ident
                added.append(ident)
            return {'added_ids': added}
        return mutate(operation)

    @app.route('/category/editor/delete', methods=['POST'])
    @login_required
    @csrf_required
    def category_editor_delete():
        def operation(data, conn):
            ident = data.get('id')
            if not repo.get_category(ident, conn=conn):
                raise repo.CategoryValidationError('Category no longer exists.')
            repo.delete_category(ident, delete_subtree=True, conn=conn)
            return {'deleted_id': ident}
        return mutate(operation)
