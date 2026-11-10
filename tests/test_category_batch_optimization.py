import pytest
from database import category_repository as repo, db_manager


@pytest.fixture
def store():
    db_manager.init_db()
    conn = db_manager._get_connection()
    try:
        conn.execute("DELETE FROM category_query_variants")
        conn.execute("DELETE FROM categories")
        conn.execute("DELETE FROM tree_metadata")
        conn.commit()
    finally:
        conn.close()
    yield
    db_manager.init_db()


@pytest.fixture
def client(store):
    from dashboard.app import app
    app.config.update(TESTING=True)
    with app.test_client() as client:
        with client.session_transaction() as session:
            session.update(logged_in=True, username='admin', auth_version=1, csrf_token='editor-test-csrf')
        yield client


def test_batch_add_categories(store):
    parent = repo.add_category("Mans", search_role="group")
    rev_before = repo.get_tree_revision()
    
    names = ["Shirts", "Jeans", "Jackets", "Shoes", "Watches"]
    added_ids = repo.add_categories_batch(names, parent_id=parent, search_role="product")
    
    assert len(added_ids) == 5
    rev_after = repo.get_tree_revision()
    # Entire batch must increment revision by exactly 1!
    assert rev_after == rev_before + 1
    
    # Verify all categories have correct parent and search_role
    for cid in added_ids:
        cat = repo.get_category(cid)
        assert cat.parent_id == parent
        assert cat.search_role == "product"
        assert cat.quality_priority_weight == 2


def test_batch_add_duplicate_and_existing_sibling_filtering(store):
    parent = repo.add_category("Fashion", search_role="group")
    repo.add_category("Shirts", parent_id=parent)
    
    # Attempt batch with an existing sibling and duplicates
    names = ["Shirts", "shirts ", "Jeans", "jeans", "Shoes"]
    added_ids = repo.add_categories_batch(names, parent_id=parent)
    
    # Only Jeans and Shoes should be added
    assert len(added_ids) == 2
    cats = [repo.get_category(cid).name for cid in added_ids]
    assert set(cats) == {"Jeans", "Shoes"}


def test_batch_add_invalid_parent_raises_error(store):
    with pytest.raises(repo.CategoryValidationError, match="Parent category with id 999999 does not exist"):
        repo.add_categories_batch(["Shirt", "Jeans"], parent_id=999999)


def test_endpoint_category_editor_children_batch(client, store):
    parent = repo.add_category("Mans", search_role="group")
    rev_start = repo.get_tree_revision()
    
    resp = client.post(
        "/category/editor/children",
        json={"parent_id": parent, "text": "Slim Fit, Regular Fit, Relaxed Fit, Oversized", "revision": rev_start},
        headers={"X-CSRF-Token": "editor-test-csrf"},
    )
    assert resp.status_code == 200
    data = resp.json
    assert len(data["added_ids"]) == 4
    # Tree revision in response should be rev_start + 1
    assert data["revision"] == rev_start + 1
    
    # Verify all 4 nodes exist under parent in the returned tree
    node_names = {n["name"] for n in data["nodes"] if n["parent_id"] == parent}
    assert {"Slim Fit", "Regular Fit", "Relaxed Fit", "Oversized"}.issubset(node_names)


def test_endpoint_category_editor_children_comma_separated(client, store):
    parent = repo.add_category("Mans", search_role="group")
    rev_start = repo.get_tree_revision()
    
    # Input with comma separation, leading/trailing whitespace, and consecutive commas
    resp = client.post(
        "/category/editor/children",
        json={"parent_id": parent, "text": "  t-shirts,  pents, ,, shirts,  ", "revision": rev_start},
        headers={"X-CSRF-Token": "editor-test-csrf"},
    )
    assert resp.status_code == 200
    data = resp.json
    assert len(data["added_ids"]) == 3
    assert data["revision"] == rev_start + 1

    node_names = {n["name"] for n in data["nodes"] if n["parent_id"] == parent}
    assert {"t-shirts", "pents", "shirts"}.issubset(node_names)



def test_discount_nearest_ancestor_with_subchildren(store):
    # Root: Fashion (default: global 60%)
    root = repo.add_category("Fashion", search_role="group")
    # Level 2: Shirts (explicit: 72%)
    shirts = repo.add_category("Shirts", parent_id=root, search_role="product", min_discount=72)
    # Level 3: Oversized (explicit: 75% override!)
    oversized = repo.add_category("Oversized", parent_id=shirts, search_role="modifier", min_discount=75)
    # Level 3: Slim Fit (default: should inherit Shirts' 72%)
    slim = repo.add_category("Slim Fit", parent_id=shirts, search_role="modifier", min_discount=None)
    # Level 4: Embroidered under Oversized (default: should inherit Oversized's 75%!)
    embroidered = repo.add_category("Embroidered", parent_id=oversized, search_role="modifier", min_discount=None)
    
    tree = repo.get_category_tree()
    
    # 1. Shirts has 72%
    assert tree.resolve_path(shirts).effective_min_discount == 72
    assert tree.resolve_path(shirts).discount_source_id == shirts
    
    # 2. Slim Fit inherits 72% from Shirts
    assert tree.resolve_path(slim).effective_min_discount == 72
    assert tree.resolve_path(slim).discount_source_id == shirts
    
    # 3. Oversized overrides to 75%
    assert tree.resolve_path(oversized).effective_min_discount == 75
    assert tree.resolve_path(oversized).discount_source_id == oversized
    
    # 4. Embroidered inherits 75% from its nearest ancestor Oversized!
    assert tree.resolve_path(embroidered).effective_min_discount == 75
    assert tree.resolve_path(embroidered).discount_source_id == oversized


def test_flatten_category_tree_uses_bulk_attempt_states(store, monkeypatch):
    from dashboard.app import _flatten_category_tree
    from analyzer.category_tree import CategoryTree

    root = repo.add_category("Mans", search_role="group")
    repo.add_categories_batch(["Shirts", "Jeans", "Shoes", "Jackets"], parent_id=root)

    tree = repo.get_category_tree()
    assert len(tree.nodes) == 5

    def fail_on_individual_query(*args, **kwargs):
        raise AssertionError("get_attempt_state called individually (N+1 query detected)!")

    monkeypatch.setattr(repo, "get_attempt_state", fail_on_individual_query)

    conn = db_manager._get_connection()
    try:
        flattened = _flatten_category_tree(tree, conn=conn)
        assert len(flattened) == 5
        names = {item["node"].name for item in flattened}
        assert names == {"Mans", "Shirts", "Jeans", "Shoes", "Jackets"}
    finally:
        conn.close()


def test_get_unresolved_claims_accepts_and_preserves_connection(store):
    from database import outbox
    conn = db_manager._get_connection()
    try:
        claims = outbox.get_unresolved_claims(conn=conn)
        assert isinstance(claims, list)
        # Connection should remain open and usable by caller
        cur = conn.cursor()
        cur.execute("SELECT 1")
        assert cur.fetchone()[0] == 1
    finally:
        conn.close()

