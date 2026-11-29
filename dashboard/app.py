from flask import Response, Flask, render_template, request, redirect, url_for, jsonify, send_file, session, abort, flash
from functools import wraps
import sys
import os
import psutil
import threading
import time as time_module
import secrets
import logging
from urllib.parse import urlsplit

# 🛡️ SECURITY: Set up audit log for auth events
auth_logger = logging.getLogger('dashboard_auth')
auth_logger.setLevel(logging.INFO)
_auth_handler = logging.FileHandler(
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'auth_audit.log'),
    encoding='utf-8'
)
_auth_handler.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(message)s'))
auth_logger.addHandler(_auth_handler)
auth_logger.propagate = False

# 🛡️ SECURITY: Rate limiter with SQLite persistence across restarts
_rate_limit_store = {}
_rate_limit_lock = threading.Lock()
_instant_post_slot = threading.BoundedSemaphore(1)


def get_trusted_client_ip():
    """Retrieve client IP, trusting reverse proxy header only when configured."""
    trust_proxy = os.environ.get('TRUST_PROXY', '0') == '1' or os.environ.get('APP_ENV') == 'production'
    if trust_proxy and request.headers.get('X-Forwarded-For'):
        ips = [ip.strip() for ip in request.headers['X-Forwarded-For'].split(',') if ip.strip()]
        if ips:
            return ips[-1]
    return request.remote_addr or '127.0.0.1'


def _is_rate_limited(key, max_attempts=5, window_seconds=60):
    """Return True if key (IP or user) has exceeded max attempts in the time window, persisted via SQLite."""
    now = time_module.time()
    cutoff = now - window_seconds
    conn = None
    try:
        conn = db_manager._get_connection()
        cur = conn.cursor()
        # Clean expired attempts
        cur.execute("DELETE FROM runtime_state WHERE key LIKE 'rate:%' AND updated_at < ?", (cutoff,))
        # Count attempts within window
        prefix = f"rate:{key}:"
        cur.execute("SELECT count(*) FROM runtime_state WHERE key LIKE ? AND updated_at >= ?", (f"{prefix}%", cutoff))
        cnt = cur.fetchone()[0]
        if cnt >= max_attempts:
            conn.commit()
            return True
        # Insert current attempt
        attempt_id = f"{prefix}{now}:{secrets.token_hex(4)}"
        cur.execute("INSERT INTO runtime_state (key, value, updated_at) VALUES (?, 'attempt', ?)", (attempt_id, now))
        conn.commit()
        return False
    except Exception:
        # Fallback to thread-safe in-memory store
        with _rate_limit_lock:
            if key not in _rate_limit_store:
                _rate_limit_store[key] = []
            timestamps = _rate_limit_store[key]
            timestamps[:] = [t for t in timestamps if now - t < window_seconds]
            if len(timestamps) >= max_attempts:
                return True
            timestamps.append(now)
            return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


# 🛡️ SECURITY: CSRF token management
def generate_csrf_token():
    if 'csrf_token' not in session:
        session['csrf_token'] = secrets.token_hex(32)
    return session['csrf_token']


def csrf_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if request.method == 'POST':
            token = request.form.get('csrf_token') or request.headers.get('X-CSRF-Token')
            stored = session.get('csrf_token')
            if not stored or not token or not secrets.compare_digest(stored, token):
                auth_logger.warning(f"CSRF violation attempt from {get_trusted_client_ip()}")
                return jsonify({"status": "error", "message": "CSRF validation failed. Please refresh and try again."}), 403
        return f(*args, **kwargs)
    return decorated


# Database file path setup
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
sys.path.append(parent_dir)

from database import db_manager
from runtime_env import load_runtime_env, master_secret, get_data_dir
from secret_store import (
    SENSITIVE_SETTING_KEYS,
    SecretConfigurationError,
    secret_is_configured,
    set_secret,
)

load_runtime_env()
app = Flask(__name__)
app.secret_key = master_secret('FLASK_SECRET_KEY')
if not app.secret_key or len(app.secret_key) < 32 or app.secret_key == 'generate_at_least_32_random_characters':
    if os.environ.get('APP_ENV') == 'production':
        raise RuntimeError("Production requires stable FLASK_SECRET_KEY (at least 32 characters) configured in master environment.")
    app.secret_key = os.urandom(32).hex()
    print("WARNING: FLASK_SECRET_KEY is missing or weak; using a temporary session key.")
app.permanent_session_lifetime = __import__('datetime').timedelta(minutes=30)

# 🛡️ SECURITY: Session cookie and body hardening
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = (
    os.environ.get('APP_ENV') == 'production'
    or os.environ.get('COOKIE_SECURE', '0') == '1'
)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024

# 🛡️ SECURITY: Inject CSRF token into all templates
@app.context_processor
def inject_csrf():
    return dict(csrf_token=generate_csrf_token)

# 🔒 LOGIN REQUIRED DECORATOR — har protected route ke upar lagega
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('logged_in'):
            return redirect(url_for('login'))
        # 🛡️ SECURITY: Verify session auth version against database
        from credential_validation import get_user_auth_version
        username = session.get('username', 'admin')
        if session.get('auth_version', 1) < get_user_auth_version(username):
            session.clear()
            return redirect(url_for('login'))
        # 🛡️ SECURITY: Enforce session timeout (max 30 min inactivity)
        last_time = session.get('last_activity')
        now = time_module.time()
        if last_time and (now - last_time) > 1800:
            session.clear()
            return redirect(url_for('login'))
        session['last_activity'] = now
        return f(*args, **kwargs)
    return decorated_function


def _is_allowed_flipkart_url(value):
    """Allow only HTTP(S) URLs hosted by Flipkart or its official short domain."""
    try:
        parts = urlsplit(value)
        hostname = (parts.hostname or '').lower().rstrip('.')
        allowed_host = (
            hostname == 'flipkart.com'
            or hostname.endswith('.flipkart.com')
            or hostname == 'fkrt.it'
            or hostname.endswith('.fkrt.it')
        )
        return (parts.scheme.lower() in {'http', 'https'} and allowed_host
                and not parts.username and not parts.password
                and parts.port in {None, 80, 443})
    except (TypeError, ValueError):
        return False

# 🔒 LOGIN / LOGOUT ROUTES
@app.route('/login', methods=['GET', 'POST'])
@csrf_required
def login():
    if session.get('logged_in'):
        return redirect(url_for('index'))

    error = None
    if request.method == 'POST':
        # 🛡️ SECURITY: Rate limiting by trusted client IP and username
        client_ip = get_trusted_client_ip()
        if _is_rate_limited(f"ip:{client_ip}"):
            auth_logger.warning(f"Rate limit hit for IP {client_ip}")
            error = "❌ Too many attempts. Please wait 60 seconds."
            return render_template('login.html', error=error)

        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')

        if username and _is_rate_limited(f"user:{username}"):
            auth_logger.warning(f"Rate limit hit for username {username} from {client_ip}")
            error = "❌ Too many attempts for this account. Please wait 60 seconds."
            return render_template('login.html', error=error)

        if len(username) > 254 or any(ord(char) < 32 for char in username):
            auth_logger.warning(f"Rejected malformed username from {client_ip}")
            return render_template('login.html', error="❌ Invalid login ID.")

        if db_manager.verify_admin(username, password):
            session.permanent = True
            session['logged_in'] = True
            session['username'] = username
            from credential_validation import get_user_auth_version
            session['auth_version'] = get_user_auth_version(username)
            session['login_time'] = time_module.time()
            # Regenerate CSRF token on login
            session['csrf_token'] = secrets.token_hex(32)
            auth_logger.info(f"Successful login: {username} from {client_ip}")
            print(f"🔒 Admin Login: {username}")
            return redirect(url_for('index'))
        else:
            auth_logger.warning(f"Failed login attempt: user='{username}' from {client_ip}")
            error = "❌ Wrong Username ya Password!"

    session['csrf_token'] = generate_csrf_token()
    return render_template('login.html', error=error)

@app.route('/logout', methods=['POST'])
@login_required
@csrf_required
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/health/live')
def health_live():
    """Liveness probe: 200 when worker/process is responsive, 503 when progress is stale >120s."""
    from runtime_health import health_tracker
    is_live, data = health_tracker.check_liveness()
    return jsonify(data), (200 if is_live else 503)


@app.route('/health/ready')
def health_ready():
    """Readiness probe: 200 when DB/gates permit operation or paused by operator, 503 if blocked."""
    from runtime_health import health_tracker
    status_code, data = health_tracker.check_readiness()
    return jsonify(data), status_code


@app.route('/health')
def health():
    """Monitoring endpoint — aliases readiness probe."""
    return health_ready()


@app.route('/health/diagnostics')
@login_required
def health_diagnostics():
    """Detailed health and outbox telemetry for authenticated admin. Never contains secrets."""
    from runtime_health import health_tracker
    return jsonify(health_tracker.get_diagnostics())

@app.route('/change_password', methods=['POST'])
@login_required
@csrf_required
def change_password():
    old_pass = request.form.get('old_password', '')
    new_pass = request.form.get('new_password', '')

    username = session.get('username', 'admin')

    if not db_manager.verify_admin(username, old_pass):
        return jsonify({"status": "error", "message": "❌ Old Password Wrong!"})

    valid, validation_message = db_manager.validate_admin_password(new_pass)
    if not valid:
        return jsonify({"status": "error", "message": validation_message})

    db_manager.update_admin_password(username, new_pass)
    from credential_validation import invalidate_user_sessions, get_user_auth_version
    invalidate_user_sessions(username)
    session['auth_version'] = get_user_auth_version(username)
    return jsonify({"status": "success", "message": "✅ Password change successfully!"})

@app.route('/')
@login_required
def index():
    status = db_manager.get_setting('bot_status', 'ON')
    total_deals = db_manager.get_total_deals_count()
    today_deals = db_manager.get_deals_today_count()
    recent_deals = db_manager.get_recent_deals(15)
    channels = db_manager.get_all_channels()
    categories = db_manager.get_all_categories()
    return render_template('index.html',
                           bot_status=status,
                           total_deals=total_deals,
                           today_deals=today_deals,
                           recent_deals=recent_deals,
                           channels_count=len(channels),
                           categories_count=len(categories))

# 2. Settings Page
@app.route('/settings')
@login_required
def settings():
    from credential_validation import get_credential_status
    from credential_recovery import key_status
    secret_status = {
        key: secret_is_configured(key) for key in SENSITIVE_SETTING_KEYS
    }
    credential_statuses = {
        key: get_credential_status(key) for key in SENSITIVE_SETTING_KEYS
    }
    # ⚡ Bot Speed & Timing Settings (Defaults ke sath)
    flash_interval = db_manager.get_setting('FLASH_INTERVAL', '3')
    round_wait = db_manager.get_setting('ROUND_WAIT', '15')
    long_sleep = db_manager.get_setting('LONG_SLEEP', '60')
    # 🚀 Keywords Per Round
    keywords_per_round = db_manager.get_setting('KEYWORDS_PER_ROUND', '4')
    default_post_format = db_manager.get_setting('DEFAULT_POST_FORMAT', 'hot_deal')
    flash_post_format = db_manager.get_setting('FLASH_POST_FORMAT', 'mega_loot')
    price_screenshot = db_manager.normalize_price_screenshot_setting(
        db_manager.get_setting('PRICE_SCREENSHOT', 'ON')
    )
    # 🚀 V2: Priority Queue Architecture Settings
    min_buyers_count = db_manager.get_setting('MIN_BUYERS_COUNT', '1000')
    max_scrape_pages = db_manager.get_setting('MAX_SCRAPE_PAGES', '3')
    max_workers = db_manager.get_setting('MAX_WORKERS', '2')
    queue_delay_post = db_manager.get_setting('QUEUE_DELAY_POST', '15')
    allow_missing_buyers = db_manager.get_setting('ALLOW_MISSING_BUYERS', 'OFF')

    return render_template('settings.html',
                           encryption_status=key_status(),
                           secret_status=secret_status,
                           credential_statuses=credential_statuses,
                           flash_interval=flash_interval, round_wait=round_wait, long_sleep=long_sleep,
                           keywords_per_round=keywords_per_round,
                           default_post_format=default_post_format,
                           flash_post_format=flash_post_format,
                           price_screenshot=price_screenshot,
                           min_buyers_count=min_buyers_count,
                           max_scrape_pages=max_scrape_pages,
                           max_workers=max_workers,
                           queue_delay_post=queue_delay_post,
                           allow_missing_buyers=allow_missing_buyers)


@app.route('/credentials/validate', methods=['POST'])
@login_required
@csrf_required
def validate_credentials():
    """Validate Bot API token and return sanitized status without exposing secrets."""
    from credential_validation import get_credential_status, record_credential_check, validate_bot_token
    bot_token = get_secret('BOT_TOKEN')
    state, msg = validate_bot_token(bot_token)
    record_credential_check('BOT_TOKEN', state, msg)
    status = get_credential_status('BOT_TOKEN')
    return jsonify({
        "status": "success",
        "bot_token": status
    })


@app.route('/save_settings', methods=['POST'])
@login_required
@csrf_required
def save_settings():
    if request.method == 'POST':
        ranges = {
            'FLASH_INTERVAL': ('flash_interval', 1, 1440),
            'ROUND_WAIT': ('round_wait', 1, 1440),
            'LONG_SLEEP': ('long_sleep', 1, 1440),
            'KEYWORDS_PER_ROUND': ('keywords_per_round', 1, 10),
            'MIN_BUYERS_COUNT': ('min_buyers_count', 0, 100000000),
            'MAX_SCRAPE_PAGES': ('max_scrape_pages', 1, 5),
            'MAX_WORKERS': ('max_workers', 1, 6),
            'QUEUE_DELAY_POST': ('queue_delay_post', 1, 3600),
        }
        numeric_settings = {}
        for key, (field, low, high) in ranges.items():
            if field not in request.form:
                continue
            try:
                value = int(request.form[field])
                if not low <= value <= high:
                    raise ValueError()
            except (ValueError, TypeError):
                return jsonify(status='error', message=f'{field} must be {low} to {high}.'), 400
            numeric_settings[key] = str(value)

        secret_fields = {
            'API_ID': 'api_id',
            'API_HASH': 'api_hash',
            'BOT_TOKEN': 'bot_token',
            'EXTRAPE_AFFID': 'extrape_affid',
            'EXTRAPE_PARAM1': 'extrape_param1',
        }
        to_save = {}
        for key, field_name in secret_fields.items():
            value = request.form.get(field_name, '').strip()
            if value:
                to_save[key] = value

        try:
            if to_save:
                from credential_validation import save_credentials_atomic
                username = session.get('username', 'admin')
                save_credentials_atomic(to_save, actor=username)
        except SecretConfigurationError as exc:
            auth_logger.error("Secure settings save rejected: master key unavailable or mismatched")
            flash(f"Settings save failed: {exc}", 'error')
            return redirect(url_for('settings'))
        except Exception as exc:
            auth_logger.error("Secure settings save failed (%s): %s", type(exc).__name__, exc)
            flash("Settings could not be saved. Check database access; no secret values were logged.", 'error')
            return redirect(url_for('settings'))

        for key, value in numeric_settings.items():
            db_manager.update_setting(key, value)
        # Save Speed Settings
        # 🚀 Keywords Per Round
        db_manager.update_setting('DEFAULT_POST_FORMAT', request.form.get('default_post_format', 'hot_deal'))
        db_manager.update_setting('FLASH_POST_FORMAT', request.form.get('flash_post_format', 'mega_loot'))
        price_ss = db_manager.normalize_price_screenshot_setting(
            request.form.get('price_screenshot', 'ON')
        )
        db_manager.update_setting('PRICE_SCREENSHOT', price_ss)
        # 🚀 V2: Priority Queue Architecture Settings
        allow_mb = 'ON' if request.form.get('allow_missing_buyers') == 'ON' else 'OFF'
        db_manager.update_setting('ALLOW_MISSING_BUYERS', allow_mb)
        print(f"💾 V2 Settings saved: MinBuyers={request.form.get('min_buyers_count')}, Workers={request.form.get('max_workers')}")

        flash('Settings saved securely. Password fields stay blank; Configured means the value is stored.', 'success')
        return redirect(url_for('settings'))

# 3. Channels Page
@app.route('/channels')
@login_required
def channels():
    all_channels = db_manager.get_all_channels()
    return render_template('channels.html', channels=all_channels)

@app.route('/add_channel', methods=['POST'])
@login_required
@csrf_required
def add_channel():
    channel_id = request.form.get('channel_id')
    channel_name = request.form.get('channel_name')
    if channel_id and channel_name:
        db_manager.add_channel(channel_id, channel_name)
    return redirect(url_for('channels'))

@app.route('/delete_channel/<channel_id>', methods=['POST'])
@login_required
@csrf_required
def delete_channel(channel_id):
    channel_id = channel_id.strip()
    if not channel_id or len(channel_id) > 100:
        return jsonify({"status": "error", "message": "Invalid channel ID"}), 400
    db_manager.delete_channel(channel_id)
    return redirect(url_for('channels'))

# ==========================================
# 4. DYNAMIC CATEGORY TREE & PREVIEW MANAGEMENT
# ==========================================
from database import category_repository
from analyzer.category_tree import CategoryTree
from analyzer.query_builder import resolve_path, build_queries
from analyzer.trend_router import match_trends
from analyzer.search_models import TrendSnapshot
from database.category_repository import CategoryValidationError, StaleRevisionError


def _flatten_category_tree(tree: CategoryTree, conn=None) -> list:
    """Perform iterative depth-first traversal of the tree to produce a flattened list for Jinja rendering.

    Avoids template recursion limits and supports arbitrary depth.
    """
    roots = tree.get_roots()
    flattened = []
    attempt_states = category_repository.get_all_attempt_states(conn=conn)
    default_attempt_state = {
        "last_attempt_at": 0.0,
        "attempt_count": 0,
        "success_count": 0,
        "consecutive_failures": 0,
        "cooldown_until": 0.0,
    }

    # Stack holds (node, depth, path_names)
    stack = [(root, 0, [root.name]) for root in reversed(roots)]
    visited = set()

    while stack:
        node, depth, path_names = stack.pop()
        if node.id in visited:
            continue
        visited.add(node.id)

        res_path = tree.resolve_path(node.id)
        cands = build_queries(res_path)
        attempt_state = attempt_states.get(node.id, default_attempt_state)
        children = tree.get_children(node.id)

        flattened.append({
            "node": node,
            "depth": depth,
            "indent_px": min(depth * 24, 160),
            "path_names": path_names,
            "has_children": len(children) > 0,
            "children_count": len(children),
            "effective_reachable": res_path.effective_reachable,
            "blocked_reason": res_path.blocked_reason,
            "effective_min_discount": res_path.effective_min_discount,
            "discount_source_id": res_path.discount_source_id,
            "effective_quality_weight": res_path.effective_quality_weight,
            "effective_post_format": res_path.effective_post_format,
            "sample_query": cands[0].query_text if cands else "(No product phrase)",
            "query_count": len(cands),
            "attempt_state": attempt_state,
        })

        for child in reversed(children):
            stack.append((child, depth + 1, path_names + [child.name]))

    return flattened


@app.route('/categories')
@login_required
def categories():
    from dashboard.category_editor import get_category_editor_snapshot
    from database.outbox import get_unresolved_claims

    conn = db_manager._get_connection()
    try:
        initial_state = get_category_editor_snapshot(conn=conn)
        all_categories = category_repository.get_all_categories(conn=conn)
        tree = CategoryTree(all_categories)
        tree_nodes = _flatten_category_tree(tree, conn=conn)
        unresolved_claims = get_unresolved_claims(conn=conn)
    finally:
        conn.close()

    return render_template(
        'categories.html',
        categories=all_categories,
        tree_nodes=tree_nodes,
        tree_revision=initial_state['revision'],
        unresolved_claims=unresolved_claims,
        initial_state=initial_state,
    )


@app.route('/category/add', methods=['POST'])
@login_required
@csrf_required
def category_add():
    name = (request.form.get('name') or '').strip()
    if not name:
        flash("Category name is required.", "error")
        return redirect(url_for('categories'))

    parent_id_raw = request.form.get('parent_id')
    parent_id = int(parent_id_raw) if parent_id_raw and parent_id_raw.strip() else None

    search_role = request.form.get('search_role', 'modifier')
    search_text = (request.form.get('search_text') or '').strip()

    prio_raw = request.form.get('priority_weight', '').strip()
    priority_weight = int(prio_raw) if prio_raw else None

    query_mode = request.form.get('query_mode', 'compose')
    min_disc_raw = request.form.get('min_discount', '').strip()
    min_discount = int(min_disc_raw) if min_disc_raw else None

    post_format = request.form.get('post_format', 'hot_deal')
    post_format_mode = request.form.get('post_format_mode', 'inherit')

    aliases_raw = (request.form.get('aliases') or '').strip()
    aliases = [a.strip() for a in aliases_raw.split(',') if a.strip()] if aliases_raw else []

    keywords = (request.form.get('keywords') or '').strip()

    enabled = request.form.get('enabled') != '0'
    children_enabled = request.form.get('children_enabled') == '1' if 'children_enabled' in request.form else False

    try:
        category_repository.add_category(
            name=name,
            parent_id=parent_id,
            enabled=enabled,
            children_enabled=children_enabled,
            priority_weight=priority_weight,
            search_role=search_role,
            search_text=search_text,
            aliases=aliases,
            query_mode=query_mode,
            min_discount=min_discount,
            post_format=post_format,
            post_format_mode=post_format_mode,
            keywords=keywords,
        )
        flash(f"Category '{name}' created successfully.", "success")
    except (CategoryValidationError, ValueError) as exc:
        flash(f"Validation error: {exc}", "error")
    except Exception as exc:
        flash(f"Failed to add category: {exc}", "error")

    return redirect(url_for('categories'))


@app.route('/category/<int:cat_id>/edit', methods=['POST'])
@login_required
@csrf_required
def category_edit(cat_id):
    name = (request.form.get('name') or '').strip()
    if not name:
        flash("Category name cannot be empty.", "error")
        return redirect(url_for('categories'))

    parent_id_raw = request.form.get('parent_id')
    parent_id = ... if parent_id_raw is None else (int(parent_id_raw) if parent_id_raw.strip() else None)

    search_role = request.form.get('search_role')
    search_text = request.form.get('search_text')

    prio_raw = request.form.get('priority_weight')
    priority_weight = ... if prio_raw is None else (int(prio_raw.strip()) if prio_raw.strip() else None)

    query_mode = request.form.get('query_mode')
    min_disc_raw = request.form.get('min_discount')
    min_discount = ... if min_disc_raw is None else (int(min_disc_raw) if min_disc_raw.strip() else None)

    post_format = request.form.get('post_format')
    post_format_mode = request.form.get('post_format_mode')

    aliases_raw = request.form.get('aliases')
    aliases = [a.strip() for a in aliases_raw.split(',') if a.strip()] if aliases_raw is not None else None

    keywords = request.form.get('keywords')

    try:
        category_repository.update_category(
            cat_id=cat_id,
            name=name,
            parent_id=parent_id,
            priority_weight=priority_weight,
            search_role=search_role,
            search_text=search_text,
            aliases=aliases,
            query_mode=query_mode,
            min_discount=min_discount,
            post_format=post_format,
            post_format_mode=post_format_mode,
            keywords=keywords,
        )
        flash("Category updated successfully.", "success")
    except (CategoryValidationError, StaleRevisionError, ValueError) as exc:
        flash(f"Update rejected: {exc}", "error")
    except Exception as exc:
        flash(f"Error updating category: {exc}", "error")

    return redirect(url_for('categories'))


@app.route('/category/<int:cat_id>/move', methods=['POST'])
@login_required
@csrf_required
def category_move(cat_id):
    new_parent_raw = request.form.get('new_parent_id', '').strip()
    new_parent_id = int(new_parent_raw) if new_parent_raw else None
    try:
        category_repository.move_category(cat_id, new_parent_id)
        flash("Category moved successfully.", "success")
    except (CategoryValidationError, ValueError) as exc:
        flash(f"Move rejected: {exc}", "error")
    except Exception as exc:
        flash(f"Error moving category: {exc}", "error")
    return redirect(url_for('categories'))


@app.route('/category/<int:cat_id>/toggle', methods=['POST'])
@login_required
@csrf_required
def category_toggle(cat_id):
    control = request.form.get('control', 'branch')
    enabled_val = request.form.get('enabled')
    enabled = enabled_val in ('true', '1', 'on', True)
    try:
        if control == 'children':
            category_repository.set_children_enabled(cat_id, enabled)
        else:
            category_repository.set_enabled(cat_id, enabled)
        return jsonify({"status": "success", "cat_id": cat_id, "control": control, "enabled": enabled})
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400


@app.route('/category/<int:cat_id>/delete', methods=['POST'])
@login_required
@csrf_required
def category_delete(cat_id):
    delete_subtree = request.form.get('delete_subtree') in ('1', 'true', True)
    try:
        if delete_subtree:
            category_repository.delete_category(cat_id, delete_subtree=True)
            flash("Category and its subtree deleted.", "success")
        else:
            category_repository.delete_category(cat_id, delete_subtree=False)
            flash("Category deleted.", "success")
    except CategoryValidationError as exc:
        flash(f"Delete rejected: {exc}", "error")
    except Exception as exc:
        flash(f"Error deleting category: {exc}", "error")
    return redirect(url_for('categories'))


@app.route('/category/preview_query', methods=['POST'])
@login_required
@csrf_required
def category_preview_query():
    cat_id_raw = request.form.get('cat_id') or (request.json or {}).get('cat_id')
    if not cat_id_raw:
        return jsonify({"status": "error", "message": "Missing cat_id"}), 400
    cat_id = int(cat_id_raw)

    tree = CategoryTree(category_repository.get_all_categories())
    node = tree.get_node(cat_id)
    if not node:
        return jsonify({"status": "error", "message": f"Category {cat_id} not found"}), 404

    res_path = tree.resolve_path(cat_id)
    candidates = build_queries(res_path)

    return jsonify({
        "status": "success",
        "cat_id": cat_id,
        "name": node.name,
        "search_role": node.search_role,
        "query_mode": node.query_mode,
        "effective_reachable": res_path.effective_reachable,
        "blocked_reason": res_path.blocked_reason,
        "effective_min_discount": res_path.effective_min_discount,
        "discount_source_id": res_path.discount_source_id,
        "effective_quality_weight": res_path.effective_quality_weight,
        "effective_post_format": res_path.effective_post_format,
        "path": [{"id": n.id, "name": n.name, "role": n.search_role, "enabled": n.enabled} for n in res_path.path_nodes],
        "queries": [
            {
                "query_text": c.query_text,
                "normalized_query": c.normalized_query,
                "role": c.search_role,
                "variant_id": c.variant_id,
            }
            for c in candidates
        ],
    })


@app.route('/category/preview_trend', methods=['POST'])
@login_required
@csrf_required
def category_preview_trend():
    data = request.get_json(silent=True) if request.is_json else request.form
    if not hasattr(data, 'get') or not isinstance(data.get('trend_phrase'), str):
        return jsonify(status='error', message='Enter a trend phrase as text.'), 400
    trend_phrase = data.get('trend_phrase').strip()
    if not trend_phrase:
        return jsonify({"status": "error", "message": "Trend phrase is required"}), 400

    tree = CategoryTree(category_repository.get_all_categories())
    snapshot = TrendSnapshot(
        phrases=[trend_phrase],
        source="dashboard_preview",
        fetched_at=time_module.time(),
        expires_at=time_module.time() + 3600,
        status="live",
    )
    matches = match_trends(snapshot, tree)

    # This is a configuration preview, not a prediction of the next queued job.
    # A due retry or coverage reservation must never replace the user's trend.
    from analyzer.search_scheduler import catalog
    from analyzer.query_builder import normalize_query
    frontier, _ = catalog(tree)
    routes, seen_queries = [], set()

    preview_matches = []
    for m in matches:
        target_node = tree.get_node(m.target_id)
        cands = frontier.get(m.target_id, []) if not m.is_blocked else []
        matched_terms = {normalize_query(term) for term in m.matched_phrases}
        exact_matches = [c for c in cands if c.variant_id is not None and c.normalized_query in matched_terms]
        if exact_matches:
            cands = exact_matches
        for candidate in cands:
            if candidate.normalized_query in seen_queries:
                continue
            seen_queries.add(candidate.normalized_query)
            path = tree.resolve_path(candidate.target_id)
            source = tree.get_node(path.discount_source_id)
            routes.append({
                'query': candidate.query_text,
                'endpoint_id': candidate.target_id,
                'path_names': [n.name for n in path.path_nodes],
                'min_discount': path.effective_min_discount,
                'discount_source': source.name if source else 'global default',
            })
        preview_matches.append({
            "target_id": m.target_id,
            "target_name": target_node.name if target_node else "",
            "path_names": [tree.get_node(nid).name for nid in m.path_ids if tree.get_node(nid)],
            "matched_phrases": m.matched_phrases,
            "specificity_score": m.specificity_score,
            "is_blocked": m.is_blocked,
            "blocked_reason": m.blocked_reason,
            "queries": [c.query_text for c in cands],
        })

    outcome = ('matched' if routes else 'unmatched' if not matches else
               'blocked' if all(m.is_blocked for m in matches) else 'no_query')
    return jsonify({
        "status": "success",
        "trend_phrase": trend_phrase,
        "matches": preview_matches,
        "outcome": outcome,
        "routes": routes[:50],
        "total_queries": len(routes),
    })


@app.route('/claim/resolve', methods=['POST'])
@login_required
@csrf_required
def claim_resolve():
    product_key = request.form.get('product_key', '').strip()
    channel_id = request.form.get('channel_id', '').strip()
    action = request.form.get('action', '').strip()
    if action == 'mark_delivered':
        action = 'confirm_delivered'
    reason = request.form.get('reason', '').strip() or "Operator dashboard resolution"
    actor = session.get('username', 'admin')

    from database import outbox
    try:
        outbox.resolve_claim(product_key, channel_id, action, reason, actor=actor)
        flash(f"Claim for {product_key} on channel {channel_id} resolved as '{action}'.", "success")
    except Exception as exc:
        flash(f"Claim resolution failed: {exc}", "error")

    return redirect(url_for('categories'))


# Backwards compatibility legacy routes
@app.route('/add_category', methods=['POST'])
@login_required
@csrf_required
def add_category():
    return category_add()


@app.route('/edit_category/<int:cat_id>', methods=['POST'])
@login_required
@csrf_required
def edit_category(cat_id):
    return category_edit(cat_id)


@app.route('/delete_category/<int:cat_id>', methods=['POST'])
@login_required
@csrf_required
def delete_category(cat_id):
    return category_delete(cat_id)

# ==========================================
# ⚡ 5. FLASH LOOT SNIPER MANAGEMENT
# ==========================================
from dashboard.category_editor import register_category_editor
register_category_editor(app, login_required, csrf_required)

@app.route('/flash_deals')
@login_required
def flash_deals():
    all_flash_keywords = db_manager.get_all_flash_keywords()
    return render_template('flash_deals.html', flash_keywords=all_flash_keywords)

@app.route('/add_flash', methods=['POST'])
@login_required
@csrf_required
def add_flash():
    keyword = request.form.get('keyword')
    min_discount = request.form.get('min_discount')

    if keyword and min_discount:
        db_manager.add_flash_keyword(keyword.strip().lower(), int(min_discount))
    return redirect(url_for('flash_deals'))

@app.route('/delete_flash/<int:keyword_id>', methods=['POST'])
@login_required
@csrf_required
def delete_flash(keyword_id):
    db_manager.delete_flash_keyword(keyword_id)
    return redirect(url_for('flash_deals'))

@app.route('/edit_flash/<int:keyword_id>', methods=['POST'])
@login_required
@csrf_required
def edit_flash(keyword_id):
    keyword = request.form.get('keyword')
    min_discount = request.form.get('min_discount')

    if keyword and min_discount:
        db_manager.update_flash_keyword(keyword_id, keyword.strip().lower(), int(min_discount))
    return redirect(url_for('flash_deals'))

# ==========================================
# 🚀 6. INSTANT POST (Link Paste → Turant Post)
# ==========================================
@app.route('/instant_post')
@login_required
def instant_post():
    return render_template('instant_post.html')

@app.route('/instant_post_send', methods=['POST'])
@login_required
@csrf_required
def instant_post_send():
    from credential_recovery import key_status
    key_health = key_status()
    if key_health['state'] != 'ready':
        return jsonify(status='error', message=key_health['message']), 503
    """
    Background thread mein product scrape + affiliate generate + Telegram post karega.
    Bot loop bilkul nahi rukega.
    """
    product_url = request.form.get('product_url', '').strip()
    post_format = request.form.get('post_format', 'default')

    if not product_url:
        return jsonify({"status": "error", "message": "❌ Link khali hai! Flipkart ka link paste karo."}), 400

    if not _is_allowed_flipkart_url(product_url):
        return jsonify({"status": "error", "message": "❌ Yeh Flipkart ka link nahi hai! Sirf Flipkart links paste karo."}), 400

    channels = db_manager.get_all_channels()
    if not channels:
        return jsonify({"status": "error", "message": "❌ Channel configured nahi hai! Pehle Settings mein channel add karo."}), 400

    channel_ids = [str(c[0]) for c in channels]

    from database import outbox
    from telegram.delivery_result import SendResult

    # Reserve execution capacity before creating a job. Rejected busy requests
    # must not create orphan pending rows that block a later submission.
    if not _instant_post_slot.acquire(blocking=False):
        return jsonify(
            status="error",
            message="An instant post is already processing in the background. Try again shortly.",
        ), 409

    # Check deduplication / enqueue into outbox
    job_payload = {
        "url": product_url,
        "link": product_url,
        "post_format": post_format,
        "kind": "instant",
    }
    try:
        job_id = outbox.enqueue_job(
            job_payload,
            channel_ids,
            kind="instant",
            priority=100,
            original_url=product_url,
        )
    except Exception:
        _instant_post_slot.release()
        return jsonify(status="error", message="Job storage unavailable; nothing was sent."), 503
    if not job_id:
        _instant_post_slot.release()
        return jsonify(
            status="error",
            message="❌ Yeh deal pehle hi post ho chuki hai ya abhi processing mein hai.",
        ), 409

    def process_instant_post(jid, url, chosen_format, target_channel_ids):
        from scraper.browser_pool import cleanup_thread
        from telegram.deal_media import cleanup_deal_media
        deal = None
        publication_started = False
        try:
            from scraper.flipkart import scrape_single_product
            from telegram.post_format import build_deal_message, resolve_post_format
            from affiliate_links import get_affiliate_link
            from publishing import publish_deal
            deal = scrape_single_product(url)
            if not deal:
                logging.getLogger('dealbuddy').warning('Instant post: product verification failed.')
                for ch in target_channel_ids:
                    outbox.finish_attempt(jid, ch, SendResult(outcome="rejected", error_code="PRODUCT_VERIFICATION_FAILED"))
                return
            affiliate = get_affiliate_link(deal.get('link') or url)
            if not affiliate:
                logging.getLogger('dealbuddy').warning('Instant post held: affiliate conversion failed.')
                for ch in target_channel_ids:
                    outbox.finish_attempt(jid, ch, SendResult(outcome="rejected", error_code="AFFILIATE_CONVERSION_FAILED"))
                return
            deal.setdefault('link', url)
            fmt = resolve_post_format(
                is_flash=False, category_format=chosen_format,
                default_format=db_manager.get_setting('DEFAULT_POST_FORMAT', 'hot_deal'),
                flash_format=db_manager.get_setting('FLASH_POST_FORMAT', 'mega_loot'),
            )
            message = build_deal_message(deal, affiliate, fmt)
            publication_started = True
            count = publish_deal(
                deal, message,
                affiliate, 'INSTANT POST', 'instant', job_id=jid
            )
            logging.getLogger('dealbuddy').info('Instant post: delivered to %s channels.', count)
        except Exception as exc:
            logging.getLogger('dealbuddy').error('Instant post failed (%s)', type(exc).__name__)
            # Only preparation failures are definitely unsent. Once publication
            # begins, preserve uncertainty instead of allowing a blind resend.
            outcome = 'unknown' if publication_started else 'rejected'
            code = 'PUBLICATION_INTERRUPTED' if publication_started else 'PREPARATION_FAILED'
            for channel in outbox.get_job(jid)['channels']:
                if channel['state'] not in ('delivered', 'failed', 'expired', 'delivery_unknown'):
                    outbox.finish_attempt(jid, channel['channel_id'], SendResult(outcome=outcome, error_code=code))
        finally:
            try:
                if deal:
                    cleanup_deal_media(deal)
            finally:
                cleanup_thread()
                _instant_post_slot.release()

    try:
        threading.Thread(
            target=process_instant_post,
            args=(job_id, product_url, post_format, channel_ids),
            daemon=True,
        ).start()
    except Exception:
        try:
            for ch in channel_ids:
                outbox.finish_attempt(job_id, ch, SendResult(outcome='rejected', error_code='WORKER_START_FAILED'))
        finally:
            _instant_post_slot.release()
        return jsonify(status="error", message="Background worker could not start; nothing was sent.", job_id=job_id), 503

    return jsonify(
        status="accepted",
        job_id=job_id,
        message="Processing accepted. Delivery is not confirmed yet; check job status.",
    ), 202


@app.route('/jobs/<job_id>', methods=['GET'])
@login_required
def get_job_status(job_id):
    """Return status and per-channel outcomes for an outbox job."""
    from database import outbox
    job = outbox.get_job(job_id)
    wants_html = 'text/html' in request.headers.get('Accept', '') and 'application/json' not in request.headers.get('Accept', '')

    if not job:
        if wants_html:
            return render_template('job_detail.html', job={"job_id": job_id, "state": "not_found", "channels": []}), 404
        return jsonify(status="error", message="Job not found"), 404

    if wants_html:
        return render_template('job_detail.html', job=job)
    return jsonify(status="success", job=job)


@app.route('/jobs/<job_id>/resolve', methods=['POST'])
@login_required
@csrf_required
def resolve_job_unknown(job_id):
    """Resolve an ambiguous delivery_unknown channel as 'suppress' or 'retry'."""
    from database import outbox
    channel_id = request.form.get('channel_id', '').strip()
    action = request.form.get('action', '').strip().lower()
    reason = request.form.get('reason', 'Operator resolution').strip()
    actor = session.get('user', 'admin')

    if not channel_id or action not in ('suppress', 'retry'):
        return jsonify(status="error", message="Invalid channel or action (must be 'suppress' or 'retry')"), 400

    try:
        outbox.resolve_unknown(job_id, channel_id, action, reason, actor)
        return jsonify(status="success", message=f"Channel {channel_id} resolved as {action}.")
    except Exception as exc:
        return jsonify(status="error", message=str(exc)), 400

# ==========================================
# 📋 POST HISTORY TAB
# ==========================================
@app.route('/post_history')
@login_required
def post_history():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 50, type=int)
    if page < 1: page = 1
    if per_page < 10: per_page = 10
    if per_page > 200: per_page = 200
    deals, total, total_pages, current_page = db_manager.get_all_deals_history(page, per_page)
    return render_template('post_history.html',
                           deals=deals,
                           total=total,
                           total_pages=total_pages,
                           current_page=current_page,
                           per_page=per_page)

# ==========================================
# 📺 LIVE TERMINAL CONSOLE
# ==========================================
@app.route('/live_console')
@login_required
def live_console():
    return render_template('console.html')

@app.route('/get_logs')
@login_required
def get_logs():
    log_file_path = os.path.join(get_data_dir(), 'bot.log')

    if not os.path.exists(log_file_path):
        return Response("Waiting for bot logs.", mimetype="text/plain")

    try:
        with open(log_file_path, 'r', encoding='utf-8', errors='replace') as f:
            lines = f.readlines()
            if not lines:
                return Response("Waiting for bot logs.", mimetype="text/plain")
            return Response("".join(lines[-100:]), mimetype="text/plain")
    except Exception as e:
        return Response("Error reading logs.", status=500, mimetype="text/plain")

@app.route('/system_stats')
@login_required
def system_stats():
    cpu = psutil.cpu_percent(interval=0.1)
    mem = psutil.virtual_memory()
    mem_used_mb = int(mem.used / (1024 * 1024))
    return jsonify({'cpu': cpu, 'mem': mem_used_mb})

@app.route('/export_logs')
@login_required
def export_logs():
    log_file_path = os.path.join(get_data_dir(), 'bot.log')
    if os.path.exists(log_file_path):
        return send_file(log_file_path, as_attachment=True, download_name='Deal_Hunter_Logs.txt')
    return "Log file abhi tak bani nahi hai.", 404

@app.route('/restart_bot', methods=['POST'])
@login_required
@csrf_required
def restart_bot():
    from runtime_control import request_restart
    if not request_restart():
        return jsonify(status='error', message='Bot worker is not running in this process. Start main.py.'), 503
    return jsonify(status='success', message='Restart requested; waiting for active work to finish.'), 202

@app.route('/clear_logs', methods=['POST'])
@login_required
@csrf_required
def clear_logs():
    log_file_path = os.path.join(get_data_dir(), 'bot.log')
    os.makedirs(os.path.dirname(log_file_path), exist_ok=True)
    with open(log_file_path, 'w', encoding='utf-8'):
        pass
    return jsonify({"status": "success"})

@app.route('/toggle_bot', methods=['POST'])
@login_required
@csrf_required
def toggle_bot():
    current = db_manager.get_setting('bot_status', 'ON')
    new_status = 'OFF' if current == 'ON' else 'ON'
    db_manager.update_setting('bot_status', new_status)
    print(f"🔴 BOT STATUS CHANGED TO: {new_status}")
    return redirect(url_for('index'))

if __name__ == '__main__':
    db_manager.init_db()
    app.run(host=os.environ.get('DASHBOARD_HOST', '127.0.0.1'), debug=False, port=5000)
