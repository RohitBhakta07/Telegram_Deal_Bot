"""Acceptance regressions for the reviewed category implementation. No live services."""
import sqlite3
import threading
from unittest.mock import Mock

import pytest

from database import category_repository as repo, db_manager, outbox
from analyzer.search_models import SearchResult, TrendSnapshot
from analyzer.search_scheduler import plan_batch, record_result
from analyzer.query_builder import build_queries


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(db_manager, 'DB_PATH', str(tmp_path / 'editor.db'))
    db_manager.init_db()
    return tmp_path


def trends(text=None):
    return TrendSnapshot([text] if text else [], 'test', 1000, 999999,
                         status='live' if text else 'unavailable')


def finish(task, now, status='success'):
    from analyzer.search_scheduler import start_task
    assert start_task(task.id, now=now) is not None
    record_result(task.id, SearchResult(status=status, error_code='timeout' if status != 'success' else None), now=now)


def test_default_discount_is_null_and_nearest_ancestor_wins(store):
    root = repo.add_category('Fashion')
    shoes = repo.add_category('Shoes', parent_id=root, search_role='product', min_discount=60)
    nike = repo.add_category('Nike', parent_id=shoes, search_role='brand', min_discount=40)
    assert repo.get_category(root).min_discount is None
    # Nearest explicit value (Nike's own 40) overrides parent Shoes' 60
    assert repo.get_category_tree().resolve_path(nike).effective_min_discount == 40
    # When Nike is default (None), it inherits from nearest parent Shoes (60)
    repo.update_category(nike, min_discount=None)
    assert repo.get_category_tree().resolve_path(nike).effective_min_discount == 60
    # When Shoes is also default (None), it falls back to global default (60)
    repo.update_category(shoes, min_discount=None)
    assert repo.get_category_tree().resolve_path(nike).effective_min_discount == 60
    # When Root is set to 0, Nike inherits from Root (0)
    repo.update_category(root, min_discount=0)
    assert repo.get_category_tree().resolve_path(nike).effective_min_discount == 0
    # When Nike explicitly sets 75, it overrides Root's 0
    repo.update_category(nike, min_discount=75)
    assert repo.get_category_tree().resolve_path(nike).effective_min_discount == 75
    db_manager.init_db()
    assert repo.get_category(shoes).min_discount is None


def test_all_exact_variants_receive_real_attempts(store):
    repo.add_category('Shoes', query_mode='exact', variants=['nike shoes', 'adidas shoes', 'puma shoes'])
    seen = set()
    for batch in range(6):
        tasks = plan_batch(repo.get_category_tree(), trends(), 3, now=1000 + batch*100)
        assert len({t.normalized_query for t in tasks}) == len(tasks)
        for task in tasks:
            seen.add(task.query)
            finish(task, 1001 + batch*100)
    assert seen == {'nike shoes', 'adidas shoes', 'puma shoes'}


def test_trend_descends_and_exact_parent_does_not_stop_children(store):
    root = repo.add_category('Fashion', query_mode='exact', variants=['fashion sale'])
    running = repo.add_category('Running', parent_id=root, search_role='product', search_text='running shoes')
    repo.add_category('Nike', parent_id=running, search_role='brand', priority_weight=100)
    adidas = repo.add_category('Adidas', parent_id=running, search_role='brand', priority_weight=1)
    for text in ['Fashion', 'Running shoes', None]:
        tasks = plan_batch(repo.get_category_tree(), trends(text), 1, now=1000, preview=True)
        assert tasks[0].query in {'Nike running shoes', 'Adidas running shoes'}
    tasks = plan_batch(repo.get_category_tree(), trends('Adidas running shoes'), 1, now=1000, preview=True)
    assert tasks[0].selected_owner_id == adidas


def test_backoff_cooldown_and_attempt_count_through_dispatch(store):
    repo.add_category('Shoes', query_mode='exact', variants=['running shoes'])
    task = plan_batch(repo.get_category_tree(), trends(), 1, now=1000)[0]
    now = 1000
    for delay in [300, 900, 3600]:
        finish(task, now, 'failed')
        saved = repo.get_search_task(task.id)
        assert saved.next_attempt_at == now + delay
        assert plan_batch(repo.get_category_tree(), trends(), 1, now=now+1) == []
        now += delay
        task = plan_batch(repo.get_category_tree(), trends(), 1, now=now)[0]
        assert task.id == saved.id
    finish(task, now, 'failed')
    assert repo.get_search_task(task.id).attempt_count == 4
    assert plan_batch(repo.get_category_tree(), trends(), 1, now=now+1) == []


def test_recovered_task_is_resumed_and_disabled_task_not_dispatched(store):
    from analyzer.search_scheduler import start_task
    node = repo.add_category('Shoes', search_role='product')
    task = plan_batch(repo.get_category_tree(), trends(), 1, now=1000)[0]
    assert start_task(task.id, now=1001)
    repo.recover_interrupted_tasks(now=1010)
    resumed = plan_batch(repo.get_category_tree(), trends(), 1, now=1020)
    assert resumed[0].id == task.id
    repo.set_enabled(node, False)
    assert start_task(task.id, now=1021) is None
    assert repo.get_search_task(task.id).state == 'cancelled'


def test_sending_and_unknown_claim_cannot_be_reused_by_same_owner(store):
    assert outbox.claim_channel('pid:A', 'channel', 'job')[0]
    assert outbox.mark_claim_sending('pid:A', 'channel', 'job')
    assert not outbox.claim_channel('pid:A', 'channel', 'job')[0]
    outbox.mark_claim_unknown('pid:A', 'channel', 'job', 'timeout')
    assert not outbox.claim_channel('pid:A', 'channel', 'job')[0]
    assert not outbox.mark_claim_sending('pid:A', 'channel', 'job')


def test_claim_receipt_check_and_insert_are_same_write_transaction(store, monkeypatch):
    original = outbox.is_product_delivered_to_channel
    observed = []
    def check(*args, **kwargs):
        observed.append(db_manager._get_connection().in_transaction)
        return original(*args, **kwargs)
    monkeypatch.setattr(outbox, 'is_product_delivered_to_channel', check)
    assert outbox.claim_channel('pid:A', 'channel', 'job')[0]
    assert observed and all(observed), 'receipt check must hold the SQLite write reservation'


@pytest.fixture
def client(store):
    from dashboard.app import app
    app.config.update(TESTING=True)
    with app.test_client() as client:
        with client.session_transaction() as session:
            session.update(logged_in=True, username='admin', auth_version=1, csrf_token='editor-test-csrf')
        yield client


def test_dashboard_exact_keywords_reach_query_variants(client):
    client.post('/category/add', data={'csrf_token':'editor-test-csrf', 'name':'Shoes',
                                     'query_mode':'exact','keywords':'nike shoes, adidas shoes'})
    node = repo.get_all_categories()[0]
    assert len(node.variants) == 2
    client.post(f'/category/{node.id}/edit', data={'csrf_token':'editor-test-csrf','name':'Shoes','keywords':'new sandals'})
    assert [q.query_text for q in build_queries(repo.get_category_tree().resolve_path(node.id))] == ['new sandals']


def test_editor_json_revision_chips_and_variant_identity(client):
    revision = repo.get_tree_revision()
    response = client.post('/category/editor/save', json={'revision':revision,'name':'Fashion','min_discount':None},
                           headers={'X-CSRF-Token':'editor-test-csrf'})
    assert response.status_code == 200
    root = response.json['id']
    revision = response.json['revision']
    response = client.post('/category/editor/children', json={'revision':revision,'parent_id':root,
                           'text':'shirt, running shoes\nshirt,,jeans'}, headers={'X-CSRF-Token':'editor-test-csrf'})
    assert response.status_code == 200
    assert [c.name for c in repo.get_categories_by_parent(root)] == ['shirt','running shoes','jeans']
    stale = client.post('/category/editor/save', json={'revision':revision,'id':root,'name':'Clobber'},
                        headers={'X-CSRF-Token':'editor-test-csrf'})
    assert stale.status_code == 409
    response = client.post('/category/editor/save', json={'revision':repo.get_tree_revision(),'id':root,
                            'name':'Fashion','query_mode':'exact','variants':[{'query_text':'fashion sale','enabled':False}]},
                           headers={'X-CSRF-Token':'editor-test-csrf'})
    assert response.status_code == 200
    variant = repo.get_category(root).variants[0]
    response = client.post('/category/editor/save', json={'revision':repo.get_tree_revision(),'id':root,
                            'name':'Fashion','variants':[{'id':variant.id,'query_text':'summer sale','enabled':True}]},
                           headers={'X-CSRF-Token':'editor-test-csrf'})
    assert response.status_code == 200
    assert repo.get_category(root).variants[0].id == variant.id


def test_publisher_requires_successful_sending_transition(store, monkeypatch):
    import publishing
    monkeypatch.setattr('credential_recovery.require_usable_key', lambda: None)
    monkeypatch.setattr(db_manager,'get_all_channels',lambda:[('channel',)])
    monkeypatch.setattr(publishing,'claim_channel',lambda *args:(True,'claimed'))
    monkeypatch.setattr(publishing,'mark_claim_sending',lambda *args:False)
    sender=Mock()
    monkeypatch.setattr(publishing,'post_deal_message',sender)
    assert publishing.publish_deal({'link':'https://example.test/?pid=A'},'text','aff','category','normal') == 0
    sender.assert_not_called()


def test_results_cannot_increment_an_unexecuted_or_waiting_attempt(store):
    repo.add_category('Shoes', search_role='product')
    task = plan_batch(repo.get_category_tree(), None, 1, now=1000)[0]
    record_result(task.id, SearchResult(status='failed'), now=1001)
    assert repo.get_search_task(task.id).attempt_count == 0
    assert repo.get_search_task(task.id).state == 'pending'
    finish(task, 1002, 'failed')
    # A duplicate result cannot consume another retry, even after its due time.
    record_result(task.id, SearchResult(status='failed'), now=2000)
    assert repo.get_search_task(task.id).attempt_count == 1


def test_concurrent_claims_have_exactly_one_winner(store):
    from concurrent.futures import ThreadPoolExecutor
    gate = threading.Barrier(2)
    def claim(job):
        gate.wait(timeout=5)
        return outbox.claim_channel('pid:RACE', 'channel', job)[0]
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(claim, ['job-a', 'job-b'])) == [False, True]


def test_repository_noop_and_missing_records_release_write_transaction(store):
    cat = repo.add_category('Shoes')
    variant = repo.add_query_variant(cat, 'shoes sale')
    for operation in (lambda: repo.update_category(cat), lambda: repo.delete_category(9999),
                      lambda: repo.update_query_variant(variant),
                      lambda: repo.update_query_variant(9999, enabled=False),
                      lambda: repo.delete_query_variant(9999)):
        operation()
        assert not db_manager._get_connection().in_transaction


def test_ambiguous_matches_rotate_in_durable_scheduler_not_preview(store):
    root = repo.add_category('Shoes', search_role='product', search_text='shoes')
    endpoints = []
    for name, phrase in [('First route', 'road'), ('Second route', 'trail')]:
        branch = repo.add_category(name, parent_id=root, search_role='modifier', search_text=phrase)
        endpoints.append(repo.add_category('Nike', parent_id=branch, search_role='brand'))
    observed = []
    for now in (1000, 1100):
        for _ in range(2):
            plan_batch(repo.get_category_tree(), trends('Nike shoes'), 1, now=now, preview=True)
        task = plan_batch(repo.get_category_tree(), trends('Nike shoes'), 1, now=now)[0]
        observed.append(task.selected_owner_id)
        finish(task, now)
    assert set(observed) == set(endpoints)


def test_trend_preview_is_not_replaced_by_unrelated_pending_retry(client):
    sheets = repo.add_category('Home', search_role='product', search_text='Bedsheets')
    task = plan_batch(repo.get_category_tree(), None, 1, now=1000)[0]
    finish(task, 1000, 'failed')
    running = repo.add_category('Running', search_role='product', search_text='running shoes')
    repo.add_category('Nike', parent_id=running, search_role='brand', priority_weight=100)
    adidas = repo.add_category('Adidas', parent_id=running, search_role='brand', priority_weight=1)
    conn = db_manager._get_connection()
    before = {table: conn.execute('SELECT * FROM ' + table).fetchall() for table in
              ('search_tasks', 'runtime_state', 'category_sibling_state', 'search_target_state')}
    response = client.post('/category/preview_trend', json={'trend_phrase':'Adidas running shoes'},
                           headers={'X-CSRF-Token':'editor-test-csrf'})
    assert response.status_code == 200
    assert response.json.get('outcome') == 'matched'
    assert [r['query'] for r in response.json['routes']] == ['Adidas running shoes']
    assert response.json['routes'][0]['endpoint_id'] == adidas
    assert all(conn.execute('SELECT * FROM ' + table).fetchall() == rows for table, rows in before.items())


def test_trend_preview_descends_exact_parent_and_reports_blocked_or_unmatched(client):
    parent = repo.add_category('Running', search_role='product', search_text='running shoes',
                               query_mode='exact', variants=['running shoes fallback'], min_discount=60)
    nike = repo.add_category('Nike', parent_id=parent, search_role='brand')
    adidas = repo.add_category('Adidas', parent_id=parent, search_role='brand', min_discount=20)
    def preview(text):
        return client.post('/category/preview_trend', json={'trend_phrase':text},
                           headers={'X-CSRF-Token':'editor-test-csrf'}).json
    result = preview('Running shoes')
    assert {r['endpoint_id'] for r in result['routes']} == {nike, adidas}
    route_by_id = {r['endpoint_id']: r for r in result['routes']}
    assert route_by_id[nike]['min_discount'] == 60 and route_by_id[nike]['discount_source'] == 'Running'
    assert route_by_id[adidas]['min_discount'] == 20 and route_by_id[adidas]['discount_source'] == 'Adidas'
    repo.set_enabled(adidas, False)
    assert preview('Adidas running shoes')['outcome'] == 'blocked'
    assert preview('Adidas running shoes')['routes'] == []
    assert preview('unconfigured xyz')['outcome'] == 'unmatched'
    assert preview('unconfigured xyz')['routes'] == []


def test_trend_preview_exact_variant_specificity_and_input_validation(client):
    repo.add_category('Audio', query_mode='exact', variants=['boat earbuds','realme earbuds','headphones'])
    headers = {'X-CSRF-Token':'editor-test-csrf'}
    result = client.post('/category/preview_trend', json={'trend_phrase':'boat earbuds'}, headers=headers)
    assert [r['query'] for r in result.json['routes']] == ['boat earbuds']
    for data in ({'trend_phrase':None}, {'trend_phrase':42}, {'trend_phrase':'   '}, []):
        assert client.post('/category/preview_trend', json=data, headers=headers).status_code == 400
    assert client.post('/category/preview_trend', data={'csrf_token':'editor-test-csrf'}).status_code == 400
