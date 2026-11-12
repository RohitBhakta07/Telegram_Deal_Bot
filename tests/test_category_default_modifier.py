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


def test_add_category_root_defaults_to_group_and_children_enabled(store):
    cid = repo.add_category("Fashion")
    cat = repo.get_category(cid)
    assert cat.search_role == "group"
    assert cat.children_enabled is True


def test_add_categories_batch_root_defaults_to_group_and_children_enabled(store):
    ids = repo.add_categories_batch(["Electronics", "Groceries"], parent_id=None)
    assert len(ids) == 2
    for cid in ids:
        cat = repo.get_category(cid)
        assert cat.search_role == "group"
        assert cat.children_enabled is True


def test_add_categories_batch_child_keywords_default_to_modifier_and_no_children(store):
    parent = repo.add_category("Shirts")
    ids = repo.add_categories_batch(["Slim Fit", "Oversized"], parent_id=parent)
    assert len(ids) == 2
    for cid in ids:
        cat = repo.get_category(cid)
        assert cat.search_role == "modifier"
        assert cat.children_enabled is False


def test_endpoint_children_root_defaults_to_group_and_children_enabled(client, store):
    rev_start = repo.get_tree_revision()
    resp = client.post(
        "/category/editor/children",
        json={"parent_id": None, "text": "Men, Women", "revision": rev_start},
        headers={"X-CSRF-Token": "editor-test-csrf"},
    )
    assert resp.status_code == 200
    data = resp.json
    assert len(data["added_ids"]) == 2
    nodes = {n["id"]: n for n in data["nodes"]}
    for cid in data["added_ids"]:
        assert nodes[cid]["search_role"] == "group"
        assert nodes[cid]["children_enabled"] is True


def test_endpoint_children_under_parent_defaults_to_modifier_and_no_children(client, store):
    parent = repo.add_category("Shoes", search_role="product", children_enabled=True)
    rev_start = repo.get_tree_revision()
    resp = client.post(
        "/category/editor/children",
        json={"parent_id": parent, "text": "Leather, Suede", "revision": rev_start},
        headers={"X-CSRF-Token": "editor-test-csrf"},
    )
    assert resp.status_code == 200
    data = resp.json
    assert len(data["added_ids"]) == 2
    nodes = {n["id"]: n for n in data["nodes"]}
    for cid in data["added_ids"]:
        assert nodes[cid]["search_role"] == "modifier"
        assert nodes[cid]["children_enabled"] is False


def test_endpoint_save_new_child_defaults_to_modifier_and_no_children(client, store):
    parent = repo.add_category("Footwear")
    rev_start = repo.get_tree_revision()
    resp = client.post(
        "/category/editor/save",
        json={"parent_id": parent, "name": "Flip Flops", "revision": rev_start},
        headers={"X-CSRF-Token": "editor-test-csrf"},
    )
    assert resp.status_code == 200
    data = resp.json
    new_id = data["id"]
    cat = repo.get_category(new_id)
    assert cat.search_role == "modifier"
    assert cat.children_enabled is False


def test_endpoint_category_add_child_defaults(client, store):
    parent = repo.add_category("Clothing")
    resp = client.post(
        "/category/add",
        data={"name": "Cotton", "parent_id": str(parent), "csrf_token": "editor-test-csrf"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    cats = repo.get_all_categories()
    match = next(c for c in cats if c.name == "Cotton")
    assert match.search_role == "modifier"
    assert match.children_enabled is False


def test_explicit_parameters_preserved(store):
    parent = repo.add_category("Sports")
    cid = repo.add_category("Cricket", parent_id=parent, search_role="product", children_enabled=True)
    cat = repo.get_category(cid)
    assert cat.search_role == "product"
    assert cat.children_enabled is True
