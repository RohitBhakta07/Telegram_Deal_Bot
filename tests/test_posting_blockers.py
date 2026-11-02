"""Reproduce the October 3 missing-ExtraPe and stuck Instant Post failures offline."""
import importlib
import sqlite3
import threading

import pytest

from database import db_manager, outbox

URL = 'https://www.flipkart.com/test/p/itm123?pid=BLOCKER1'


@pytest.fixture
def posting_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db_manager, 'DB_PATH', str(tmp_path / 'posting.db'))
    db_manager.init_db()
    db_manager.add_channel('@test', 'Test')
    return tmp_path


def test_absent_fallback_setting_holds_without_secret_lookup(posting_db, monkeypatch):
    import affiliate_links
    # Offline equivalent of ExtraPe returning the original URL when API credentials are absent.
    monkeypatch.setattr(affiliate_links, 'get_sync_link', lambda url: url)
    assert affiliate_links.get_affiliate_link(URL) is None


@pytest.fixture
def instant_client(posting_db, monkeypatch):
    dashboard = importlib.import_module('dashboard.app')
    from credential_validation import get_user_auth_version
    monkeypatch.setattr(dashboard, '_instant_post_slot', threading.BoundedSemaphore(1))
    client = dashboard.app.test_client()
    with client.session_transaction() as session:
        session.update(logged_in=True, username='admin', csrf_token='synthetic-csrf',
                       auth_version=get_user_auth_version('admin'))
    return dashboard, client


def test_busy_instant_post_does_not_leave_an_unprocessed_job(instant_client):
    dashboard, client = instant_client
    with dashboard._instant_post_slot:
        response = client.post('/instant_post_send', data={'product_url': URL, 'csrf_token': 'synthetic-csrf'})
    assert response.status_code == 409
    with sqlite3.connect(db_manager.DB_PATH) as conn:
        assert conn.execute('SELECT count(*) FROM jobs').fetchone()[0] == 0


def test_pre_send_exception_is_failed_and_allows_fresh_attempt(instant_client, monkeypatch):
    dashboard, client = instant_client
    import scraper.flipkart
    # Execute the route's task synchronously; all actual network work is replaced at the scraper boundary.
    class ImmediateThread:
        def __init__(self, target, args, **kwargs):
            self.target, self.args = target, args
        def start(self):
            self.target(*self.args)
    monkeypatch.setattr(dashboard.threading, 'Thread', ImmediateThread)
    def broken_scrape(url):
        raise ValueError('synthetic secret must never appear in job errors')
    monkeypatch.setattr(scraper.flipkart, 'scrape_single_product', broken_scrape)
    response = client.post('/instant_post_send', data={'product_url': URL, 'csrf_token': 'synthetic-csrf'})
    assert response.status_code == 202
    job = outbox.get_job(response.get_json()['job_id'])
    assert job['state'] == 'failed'
    assert job['channels'][0]['last_error'] == 'PREPARATION_FAILED'
    assert outbox.enqueue_job({'link': URL}, ['@test']) is not None


def test_thread_start_failure_does_not_leave_pending_job(instant_client, monkeypatch):
    dashboard, client = instant_client
    class BrokenThread:
        def __init__(self, **kwargs):
            pass
        def start(self):
            raise RuntimeError('cannot start')
    monkeypatch.setattr(dashboard.threading, 'Thread', BrokenThread)
    response = client.post('/instant_post_send', data={'product_url': URL, 'csrf_token': 'synthetic-csrf'})
    assert response.status_code == 503
    assert not outbox.is_product_delivered_or_active('pid:BLOCKER1', '@test')
    assert dashboard._instant_post_slot.acquire(blocking=False)
    dashboard._instant_post_slot.release()


def test_interruption_after_publication_begins_requires_review(instant_client, monkeypatch):
    dashboard, client = instant_client
    import affiliate_links
    import publishing
    import scraper.flipkart
    from telegram import post_format
    class ImmediateThread:
        def __init__(self, target, args, **kwargs):
            self.target, self.args = target, args
        def start(self):
            self.target(*self.args)
    monkeypatch.setattr(dashboard.threading, 'Thread', ImmediateThread)
    monkeypatch.setattr(scraper.flipkart, 'scrape_single_product', lambda _: {'link': URL})
    monkeypatch.setattr(affiliate_links, 'get_affiliate_link', lambda _: 'https://fkrt.co/synthetic')
    monkeypatch.setattr(post_format, 'build_deal_message', lambda *args: 'synthetic')
    def interrupted(*args, **kwargs):
        raise TimeoutError('possible submission')
    monkeypatch.setattr(publishing, 'publish_deal', interrupted)
    response = client.post('/instant_post_send', data={'product_url': URL, 'csrf_token': 'synthetic-csrf'})
    job = outbox.get_job(response.get_json()['job_id'])
    assert job['state'] == 'delivery_unknown'
    assert outbox.enqueue_job({'link': URL}, ['@test']) is None
