"""Real browser acceptance using a loopback server and synthetic SQLite only."""
import threading
from pathlib import Path

import pytest
from werkzeug.serving import make_server
from database import db_manager, category_repository as repo


@pytest.fixture
def editor_browser(tmp_path, monkeypatch):
    from dashboard.app import app
    from playwright.sync_api import sync_playwright
    monkeypatch.setattr(db_manager, 'DB_PATH', str(tmp_path / 'browser.db'))
    db_manager.init_db()
    root = repo.add_category('Fashion')
    footwear = repo.add_category('Footwear', parent_id=root, search_role='product', search_text='shoes')
    running = repo.add_category('Running', parent_id=footwear, search_role='product', search_text='running shoes')
    repo.add_category('Nike', parent_id=running, search_role='brand', min_discount=60)
    repo.add_category('Adidas', parent_id=running, search_role='brand')
    server = make_server('127.0.0.1', 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as p:
            options = {'headless': True}
            if not Path(p.chromium.executable_path).exists():
                candidates = [Path(r'C:\Program Files\Google\Chrome\Application\chrome.exe'),
                              Path(r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe')]
                installed = next((c for c in candidates if c.exists()), None)
                if not installed:
                    pytest.skip('Chromium/Chrome is required for browser acceptance')
                options['executable_path'] = str(installed)
            browser = p.chromium.launch(**options)
            context = browser.new_context(viewport={'width': 1440, 'height': 1000})
            cookie = app.session_interface.get_signing_serializer(app).dumps(
                {'logged_in': True, 'username': 'admin', 'auth_version': 1, 'csrf_token': 'browser-test'})
            context.add_cookies([{'name': app.config['SESSION_COOKIE_NAME'], 'value': cookie, 'url': url}])
            page = context.new_page()
            page.emulate_media(reduced_motion='reduce')
            # No remote provider is contacted by this acceptance test.
            page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url) else route.abort())
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(url + '/categories')
            yield page, url, root, errors
            context.close()
            browser.close()
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_cascading_editor_desktop_mobile_save_reload(editor_browser):
    from playwright.sync_api import expect
    page, url, root, errors = editor_browser
    def open_path():
        for label in ('Fashion', 'Footwear', 'Running', 'Nike'):
            page.locator('.ce-chip').filter(has_text=label).first.click()
    open_path()
    expect(page.locator('.ce-card')).to_have_count(4)
    nike = page.locator('.ce-card').last
    expect(nike.locator('.ce-effective')).to_contain_text('60%')
    nike.get_by_label('Priority').fill('90')
    nike.get_by_label('Category / keyword name').fill('Nike Sports')
    nike.get_by_role('button', name='Save changes').click()
    expect(page.locator('#ce-feedback')).to_have_text('Nike Sports saved.')
    nike = page.locator('.ce-card').last
    nike.get_by_label('Add child keywords').fill('trail shoes, road shoes, trail shoes')
    nike.get_by_label('Add child keywords').press('Enter')
    expect(page.locator('.ce-card').last.locator('.ce-chip')).to_have_count(2)
    # Enter creates chips from input; a space does not split a multi-word phrase.
    child_input = page.locator('.ce-card').last.get_by_label('Add child keywords')
    child_input.fill('walking shoes')
    child_input.press('Enter')
    expect(page.locator('.ce-card').last.locator('.ce-chip')).to_have_count(3)
    page.locator('.ce-card').last.get_by_role('button', name='Close Nike Sports panel').click()
    expect(page.locator('.ce-card')).to_have_count(3)
    page.locator('.ce-card').last.locator('.ce-chip').filter(has_text='Nike Sports').click()
    expect(page.locator('.ce-card').last.get_by_label('Priority')).to_have_value('90')
    expect(page.locator('.ce-card').last.locator('.ce-chip')).to_have_count(3)
    # Exact variants edit, retain stable identity, and individually disable.
    nike = page.locator('.ce-card').last
    nike.locator('summary').click()
    nike.get_by_label('Query mode').select_option('exact')
    nike.get_by_role('button', name='+ Exact query', exact=True).click()
    nike.get_by_label('Exact query', exact=True).fill('nike running shoes sale')
    nike.get_by_label('Enable exact query', exact=True).uncheck()
    nike.get_by_role('button', name='Save changes').click()
    expect(page.locator('#ce-feedback')).to_have_text('Nike Sports saved.')
    page.reload()
    open_path()
    nike = page.locator('.ce-card').last
    nike.locator('summary').click()
    expect(nike.get_by_label('Enable exact query', exact=True)).not_to_be_checked()
    expect(nike.get_by_label('Exact query', exact=True)).to_have_value('nike running shoes sale')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    screenshots = Path(__file__).resolve().parents[1] / 'tmp' / 'category-editor-verification'
    screenshots.mkdir(parents=True, exist_ok=True)
    page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
    page.screenshot(path=str(screenshots / 'desktop.png'), full_page=True)
    page.set_viewport_size({'width': 390, 'height': 844})
    expect(page.locator('.ce-card:visible')).to_have_count(1)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.get_by_role('button', name='← Back', exact=True).click()
    expect(page.locator('.ce-card:visible').get_by_label('Category / keyword name')).to_have_value('Running')
    # Keyboard activates child chips on mobile.
    chip = page.locator('.ce-card:visible .ce-chip').filter(has_text='Adidas')
    chip.focus(); page.keyboard.press('Enter')
    expect(page.locator('.ce-card:visible').get_by_label('Category / keyword name')).to_have_value('Adidas')
    page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
    page.screenshot(path=str(screenshots / 'mobile.png'), full_page=True)
    assert errors == []


def test_editor_request_lock_and_mobile_header(editor_browser):
    from playwright.sync_api import expect
    page, url, root, errors = editor_browser
    page.locator('.ce-chip').filter(has_text='Fashion').click()
    page.locator('.ce-chip').filter(has_text='Footwear').click()
    first = page.locator('.ce-card').first
    first.get_by_label('Category / keyword name').fill('Fashion draft')
    # Hold fetch until the test explicitly releases it, simulating a slow network.
    page.evaluate("""() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        if (String(args[0]).includes('/category/editor/save')) {
          await new Promise(resolve => { window.releaseEditorSave = resolve; });
        }
        return original(...args);
      };
    }""")
    first.get_by_role('button', name='Save changes').click()
    expect(page.locator('.ce-card').last.get_by_label('Category / keyword name')).to_be_disabled()
    expect(page.locator('#ce-refresh')).to_be_disabled()
    page.evaluate('window.releaseEditorSave()')
    expect(page.locator('#ce-feedback')).to_have_text('Fashion draft saved.')
    expect(page.locator('.ce-card').last.get_by_label('Category / keyword name')).to_be_enabled()
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.locator('.app-header').bounding_box()['height'] <= 72
    assert page.locator('.app-header .breadcrumb').bounding_box()['height'] <= 64
    assert errors == []
