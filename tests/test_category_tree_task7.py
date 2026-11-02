"""Unit and integration tests for Task 7: Dashboard category tree management,

dual toggles, safe query previews, trend simulation, and claim reconciliation.
"""

import pytest
from unittest.mock import patch
from dashboard.app import app
from database import db_manager, category_repository, outbox
from analyzer.search_models import CategoryRecord


@pytest.fixture
def auth_client(tmp_path, monkeypatch):
    """Provide isolated test client with an authenticated admin session."""
    db_file = tmp_path / "dash_task7_test.db"
    monkeypatch.setattr(db_manager, "DB_PATH", str(db_file))
    monkeypatch.setenv("ENCRYPTION_KEY", "d" * 64)
    monkeypatch.setenv("FLASK_SECRET_KEY", "s" * 64)
    db_manager.init_db()

    app.config.update(TESTING=True)
    client = app.test_client()

    with client.session_transaction() as sess:
        sess["logged_in"] = True
        sess["username"] = "admin"
        sess["csrf_token"] = "valid-csrf-token-1234"
        sess["auth_version"] = 1

    return client


def test_categories_page_renders_tree_hierarchy(auth_client):
    """GET /categories renders the tree hierarchy, badges, and revision."""
    # Seed a multi-level hierarchy
    root_id = category_repository.add_category("Fashion", search_role="group")
    footwear_id = category_repository.add_category("Footwear", parent_id=root_id, search_role="product", search_text="shoes")
    category_repository.add_category("Sneakers", parent_id=footwear_id, search_role="product", search_text="sneakers", priority_weight=80)

    resp = auth_client.get("/categories")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert "Dynamic Category Hierarchy" in html
    assert "Fashion" in html
    assert "Footwear" in html
    assert "Sneakers" in html
    assert "REV #" in html
    assert "ce-panels" in html
    state = auth_client.get('/category/editor/state').json
    assert {n['search_role'] for n in state['nodes']} == {'group', 'product'}
    assert next(n for n in state['nodes'] if n['name'] == 'Sneakers')['priority_weight'] == 80


def test_add_category_root_and_child(auth_client):
    """POST /category/add creates root and child nodes with validated fields."""
    # Add root
    resp = auth_client.post("/category/add", data={
        "csrf_token": "valid-csrf-token-1234",
        "name": "Electronics",
        "search_role": "group",
        "min_discount": "25",
        "post_format_mode": "inherit",
    }, follow_redirects=True)
    assert resp.status_code == 200

    cats = category_repository.get_all_categories()
    elec = next(c for c in cats if c.name == "Electronics")
    assert elec.parent_id is None
    assert elec.priority_weight is None  # preserved blank

    # Add child
    resp_child = auth_client.post("/category/add", data={
        "csrf_token": "valid-csrf-token-1234",
        "name": "Laptops",
        "parent_id": str(elec.id),
        "search_role": "product",
        "search_text": "gaming laptops",
        "priority_weight": "75",
        "aliases": "notebooks, portable pc",
    }, follow_redirects=True)
    assert resp_child.status_code == 200

    cats = category_repository.get_all_categories()
    laptop = next(c for c in cats if c.name == "Laptops")
    assert laptop.parent_id == elec.id
    assert laptop.priority_weight == 75
    assert laptop.search_text == "gaming laptops"
    assert "notebooks" in laptop.aliases


def test_edit_category_updates_fields_and_preserves_blank_priority(auth_client):
    """POST /category/<id>/edit updates fields and handles blank priority."""
    cat_id = category_repository.add_category("Mobiles", priority_weight=60)

    # Edit and leave priority blank
    resp = auth_client.post(f"/category/{cat_id}/edit", data={
        "csrf_token": "valid-csrf-token-1234",
        "name": "Smartphones",
        "search_role": "product",
        "search_text": "5g smartphones",
        "priority_weight": "",  # Blank
        "min_discount": "30",
        "post_format_mode": "explicit",
        "post_format": "mega_loot",
        "aliases": "mobiles, cell phones",
    }, follow_redirects=True)
    assert resp.status_code == 200

    node = category_repository.get_category(cat_id)
    assert node.name == "Smartphones"
    assert node.search_text == "5g smartphones"
    assert node.priority_weight is None  # genuinely NULL
    assert node.min_discount == 30
    assert "mobiles" in node.aliases


def test_move_category_reparents_and_prevents_cycles(auth_client):
    """POST /category/<id>/move moves nodes and prevents cycle creation."""
    c1 = category_repository.add_category("Root 1")
    c2 = category_repository.add_category("Child 1", parent_id=c1)
    c3 = category_repository.add_category("Root 2")

    # Move c2 under c3
    resp = auth_client.post(f"/category/{c2}/move", data={
        "csrf_token": "valid-csrf-token-1234",
        "new_parent_id": str(c3),
    }, follow_redirects=True)
    assert resp.status_code == 200
    assert category_repository.get_category(c2).parent_id == c3

    # Attempt cycle: move c3 under c2
    resp_cycle = auth_client.post(f"/category/{c3}/move", data={
        "csrf_token": "valid-csrf-token-1234",
        "new_parent_id": str(c2),
    }, follow_redirects=True)
    assert resp_cycle.status_code == 200
    # Error flashed, parent unchanged
    assert category_repository.get_category(c3).parent_id is None


def test_toggle_category_controls_branch_and_children(auth_client):
    """POST /category/<id>/toggle toggles branch and children_enabled independently."""
    cat_id = category_repository.add_category("Audio")

    # Toggle branch off
    resp = auth_client.post(f"/category/{cat_id}/toggle", data={
        "csrf_token": "valid-csrf-token-1234",
        "control": "branch",
        "enabled": "false",
    })
    assert resp.status_code == 200
    assert resp.json["status"] == "success"
    assert category_repository.get_category(cat_id).enabled is False
    assert category_repository.get_category(cat_id).children_enabled is True

    # Toggle children off
    resp2 = auth_client.post(f"/category/{cat_id}/toggle", data={
        "csrf_token": "valid-csrf-token-1234",
        "control": "children",
        "enabled": "false",
    })
    assert resp2.status_code == 200
    assert category_repository.get_category(cat_id).children_enabled is False


def test_delete_category_single_and_subtree(auth_client):
    """POST /category/<id>/delete handles single deletion (reparenting) vs subtree deletion."""
    parent_id = category_repository.add_category("Parent")
    child_id = category_repository.add_category("Child", parent_id=parent_id)

    # Deleting parent without delete_subtree deletes parent and reparents child to root (None)
    resp_single = auth_client.post(f"/category/{parent_id}/delete", data={
        "csrf_token": "valid-csrf-token-1234",
    }, follow_redirects=True)
    assert resp_single.status_code == 200
    assert category_repository.get_category(parent_id) is None
    child_node = category_repository.get_category(child_id)
    assert child_node is not None
    assert child_node.parent_id is None

    # Now create another parent & child, and test delete_subtree
    p2 = category_repository.add_category("Parent2")
    c2 = category_repository.add_category("Child2", parent_id=p2)
    resp_sub = auth_client.post(f"/category/{p2}/delete", data={
        "csrf_token": "valid-csrf-token-1234",
        "delete_subtree": "1",
    }, follow_redirects=True)
    assert resp_sub.status_code == 200
    assert category_repository.get_category(p2) is None
    assert category_repository.get_category(c2) is None


def test_preview_query_endpoint(auth_client):
    """POST /category/preview_query returns path and composed queries."""
    f_id = category_repository.add_category("Fashion", search_role="group")
    foot_id = category_repository.add_category("Footwear", parent_id=f_id, search_role="product", search_text="shoes")
    snk_id = category_repository.add_category("Sneakers", parent_id=foot_id, search_role="product", search_text="running shoes")
    nike_id = category_repository.add_category("Nike", parent_id=snk_id, search_role="brand", search_text="Nike")

    resp = auth_client.post("/category/preview_query", data={
        "csrf_token": "valid-csrf-token-1234",
        "cat_id": str(nike_id),
    })
    assert resp.status_code == 200
    data = resp.json
    assert data["status"] == "success"
    assert data["effective_reachable"] is True
    assert len(data["queries"]) == 1
    assert data["queries"][0]["query_text"] == "Nike running shoes"


def test_preview_trend_endpoint(auth_client):
    """POST /category/preview_trend matches trends against the category tree."""
    f_id = category_repository.add_category("Fashion", search_role="group")
    foot_id = category_repository.add_category("Footwear", parent_id=f_id, search_role="product", search_text="shoes")
    snk_id = category_repository.add_category("Sneakers", parent_id=foot_id, search_role="product", search_text="running shoes")
    nike_id = category_repository.add_category("Nike", parent_id=snk_id, search_role="brand", search_text="Nike")

    resp = auth_client.post("/category/preview_trend", data={
        "csrf_token": "valid-csrf-token-1234",
        "trend_phrase": "Nike running shoes",
    })
    assert resp.status_code == 200
    data = resp.json
    assert data["status"] == "success"
    assert len(data["matches"]) > 0
    match = data["matches"][0]
    assert match["target_id"] == nike_id
    assert "Nike running shoes" in match["queries"]
    assert match["is_blocked"] is False


def test_claim_resolve_reconciliation(auth_client):
    """POST /claim/resolve allows operators to resolve unknown or stuck claims."""
    # Seed an unknown delivery claim
    outbox.claim_channel("pid:TEST1234", "@test_chan", 999)
    outbox.mark_claim_unknown("pid:TEST1234", "@test_chan", job_id="test_job", error="Simulated timeout")

    unresolved = outbox.get_unresolved_claims()
    assert len(unresolved) == 1

    # Operator resolves as mark_delivered
    resp = auth_client.post("/claim/resolve", data={
        "csrf_token": "valid-csrf-token-1234",
        "product_key": "pid:TEST1234",
        "channel_id": "@test_chan",
        "action": "mark_delivered",
        "reason": "Verified manually on Telegram channel",
    }, follow_redirects=True)
    assert resp.status_code == 200

    # Claim should be resolved and no longer in unresolved
    unresolved_after = outbox.get_unresolved_claims()
    assert len(unresolved_after) == 0
    assert outbox.is_product_delivered_to_channel("pid:TEST1234", "@test_chan") is True
