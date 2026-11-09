import sqlite3
import os
import time
import random
import threading
import bcrypt
import hashlib
import hmac
import secrets

try:
    import psycopg
except ImportError:
    psycopg = None

from runtime_env import database_path
from database import engine

# Database file path setup
DB_PATH = str(database_path())

# Connection pool for thread safety
_connection_cache = engine._sqlite_cache

DBIntegrityErrors = (sqlite3.IntegrityError,)
if psycopg is not None:
    DBIntegrityErrors = (sqlite3.IntegrityError, psycopg.IntegrityError)


class _PGConnectionProxy:
    """Wrapper around psycopg connection to handle cursor translation and pool return."""

    def __init__(self, conn, pool):
        self._conn = conn
        self._pool = pool
        self._closed = False

    def cursor(self, *args, **kwargs):
        cur = self._conn.cursor(*args, **kwargs)
        return _PGCursorProxy(cur)

    def execute(self, sql, params=None):
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    def commit(self):
        return self._conn.commit()

    def rollback(self):
        return self._conn.rollback()

    def close(self):
        if not self._closed:
            self._closed = True
            try:
                self._conn.rollback()
            except Exception:
                pass
            try:
                self._pool.putconn(self._conn)
            except Exception:
                pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is not None:
            try:
                self.rollback()
            except Exception:
                pass
        self.close()

    def __del__(self):
        self.close()

    def __getattr__(self, name):
        return getattr(self._conn, name)


def _normalize_pg_row(row):
    """Normalize PostgreSQL types (e.g. datetime) to SQLite-compatible strings."""
    if row is None:
        return None
    import datetime
    if isinstance(row, (tuple, list)):
        return tuple(
            val.strftime("%Y-%m-%d %H:%M:%S") if isinstance(val, (datetime.datetime, datetime.date)) else val
            for val in row
        )
    return row


class _PGCursorProxy:
    """Wrapper around psycopg cursor for query parameter and dialect translation."""

    def __init__(self, cursor):
        self._cursor = cursor
        self._lastrowid = None

    @property
    def lastrowid(self):
        return self._lastrowid

    def execute(self, sql, params=None):
        if sql.strip().upper() in ("BEGIN", "BEGIN IMMEDIATE"):
            if getattr(self._cursor.connection, "autocommit", False):
                self._cursor.execute("BEGIN")
            return self
        if "?" in sql and "%s" not in sql:
            translated = engine.translate_query(sql, "postgres")
        else:
            translated = sql
        if params is None:
            self._cursor.execute(translated)
        else:
            self._cursor.execute(translated, params)
        return self

    def executemany(self, sql, seq_of_params):
        if "?" in sql and "%s" not in sql:
            translated = engine.translate_query(sql, "postgres")
        else:
            translated = sql
        self._cursor.executemany(translated, seq_of_params)
        return self

    def fetchone(self):
        row = self._cursor.fetchone()
        return _normalize_pg_row(row)

    def fetchall(self):
        rows = self._cursor.fetchall()
        if rows is None:
            return []
        return [_normalize_pg_row(r) for r in rows]

    def fetchmany(self, size=None):
        rows = self._cursor.fetchmany(size) if size is not None else self._cursor.fetchmany()
        if rows is None:
            return []
        return [_normalize_pg_row(r) for r in rows]

    def __iter__(self):
        for r in self._cursor:
            yield _normalize_pg_row(r)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            self._cursor.close()
        except Exception:
            pass

    def __getattr__(self, name):
        return getattr(self._cursor, name)


def _t(sql: str) -> str:
    """Translate query if running in PostgreSQL mode."""
    if engine.is_postgres():
        return engine.translate_query(sql, "postgres")
    return sql


def _get_connection(retries=3):
    """Database connection routed through database/engine.py."""
    if engine.is_postgres():
        pool = engine.get_pool()
        conn = pool.getconn()
        return _PGConnectionProxy(conn, pool)
    else:
        return engine._get_sqlite_connection(db_path=DB_PATH, retries=retries)


def _enable_secure_db_pragmas(conn):
    """Enable durability and privacy-related SQLite options."""
    engine._enable_sqlite_pragmas(conn)


def _hash_password(password):
    """bcrypt password hashing with built-in salt."""
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()

def _check_password(password, stored_hash):
    """Verify bcrypt plus older PBKDF2/SHA-256 hashes during migration."""
    try:
        if stored_hash.startswith(("$2a$", "$2b$", "$2y$")):
            return bcrypt.checkpw(password.encode(), stored_hash.encode())
        if '$' in stored_hash:
            salt, expected = stored_hash.split('$', 1)
            computed = hashlib.pbkdf2_hmac(
                'sha256', password.encode(), salt.encode(), 100000
            ).hex()
            return hmac.compare_digest(computed, expected)
        computed = hashlib.sha256(password.encode()).hexdigest()
        return hmac.compare_digest(computed, stored_hash)
    except Exception:
        return False


def validate_admin_password(password):
    """Return (valid, message) for dashboard password policy."""
    if len((password or '').encode('utf-8')) > 72:
        return False, "Password must be at most 72 UTF-8 bytes."
    if len(password or "") < 8:
        return False, "Password must be at least 8 characters."
    if not any(char.isalpha() for char in password):
        return False, "Password must include at least one letter."
    if not any(char.isdigit() for char in password):
        return False, "Password must include at least one number."
    if password.lower() in {"admin123456", "password1234", "admin123456789"}:
        return False, "Choose a less predictable password."
    return True, ""

def preload_cache(conn=None):
    """Preload 30-day delivery receipts, categories, and settings into FastCache."""
    from database.cache import get_fast_cache
    from database.outbox import extract_product_key

    cache = get_fast_cache()
    close_at_end = False
    if conn is None:
        conn = _get_connection()
        close_at_end = True

    try:
        cur = conn.cursor()
        # 1. 30-day delivery receipts
        cutoff = time.time() - (30 * 86400)
        receipt_map = {}
        try:
            sql = _t("SELECT product_key, channel_id FROM delivery_receipts WHERE delivered_at >= ?")
            cur.execute(sql, (cutoff,))
            for pkey, ch_id in cur.fetchall():
                pkey_str = str(pkey)
                ch_str = str(ch_id)
                if pkey_str not in receipt_map:
                    receipt_map[pkey_str] = set()
                receipt_map[pkey_str].add(ch_str)
        except Exception:
            pass

        # Also load recent sent_deals for legacy links without delivery_receipts
        try:
            sql = _t("SELECT original_link FROM sent_deals ORDER BY id DESC LIMIT 5000")
            cur.execute(sql)
            for (orig_link,) in cur.fetchall():
                if orig_link:
                    pkey = extract_product_key(orig_link)
                    if pkey not in receipt_map:
                        receipt_map[pkey] = {""}
                    else:
                        receipt_map[pkey].add("")
        except Exception:
            pass

        cache.prime_deduplication(receipt_map)

        # 2. Categories
        try:
            cur.execute(_t("""
                SELECT id, name, keywords, min_discount,
                       COALESCE(NULLIF(TRIM(priority), ''), 'MEDIUM') AS priority,
                       COALESCE(NULLIF(TRIM(post_format), ''), 'default') AS post_format
                FROM categories
                ORDER BY id
            """))
            cat_list = [
                {
                    "id": r[0],
                    "name": r[1],
                    "keywords": r[2],
                    "min_discount": r[3],
                    "priority": r[4],
                    "post_format": r[5] if len(r) > 5 else "default",
                }
                for r in cur.fetchall()
            ]
            cache.set_categories(cat_list)
        except Exception:
            pass

        # 3. Settings
        try:
            cur.execute(_t("SELECT key, value FROM settings"))
            for k, v in cur.fetchall():
                cache.set_setting(str(k), v)
        except Exception:
            pass

        # 4. Channels
        try:
            cur.execute(_t("SELECT channel_id, channel_name FROM channels"))
            chans = cur.fetchall()
            cache.set_setting("_active_channels", chans)
        except Exception:
            pass
    finally:
        if close_at_end:
            conn.close()


def _sync_pg_sequences(cur, conn):
    """Synchronize PostgreSQL identity sequences to prevent duplicate key violations."""
    try:
        cur.execute("""
            SELECT c.relname AS table_name, a.attname AS column_name, s.relname AS seq_name, n.nspname AS schema_name
            FROM pg_class s
            JOIN pg_depend d ON d.objid = s.oid
            JOIN pg_class c ON c.oid = d.refobjid
            JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = d.refobjsubid
            JOIN pg_namespace n ON n.oid = s.relnamespace
            WHERE s.relkind = 'S' AND n.nspname = 'public';
        """)
        seq_records = cur.fetchall()
        for tbl, col, seq, nsp in seq_records:
            try:
                cur.execute("SAVEPOINT sp_seq")
                cur.execute(f'SELECT coalesce(max("{col}"), 0) FROM "{tbl}"')
                row = cur.fetchone()
                max_id = row[0] if row and row[0] is not None else 0
                new_val = max(int(max_id), 1)
                is_called = bool(max_id > 0)
                cur.execute(f'SELECT setval(\'"{nsp}"."{seq}"\', %s, %s)', (new_val, is_called))
                cur.execute("RELEASE SAVEPOINT sp_seq")
            except Exception:
                try:
                    cur.execute("ROLLBACK TO SAVEPOINT sp_seq")
                except Exception:
                    pass
        conn.commit()
    except Exception as e:
        logger.warning("Could not synchronize PostgreSQL sequences: %s", e)


def init_db():
    if engine.is_postgres():
        conn = _get_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT to_regclass('public.schema_version')")
            row = cur.fetchone()
            if not row or row[0] is None:
                schema_path = os.path.join(os.path.dirname(__file__), "pg_schema.sql")
                if os.path.exists(schema_path):
                    with open(schema_path, "r", encoding="utf-8") as f:
                        cur.execute(f.read())
                    conn.commit()

            # Ensure default admin user exists
            cur.execute("SELECT COUNT(*) FROM admin_users")
            if cur.fetchone()[0] == 0:
                default_hash = _hash_password(secrets.token_urlsafe(32))
                cur.execute("INSERT INTO admin_users (username, password_hash) VALUES (%s, %s)",
                            ("admin", default_hash))
                print("[INFO] Dashboard admin initialized. Run reset_dashboard_login.py before login.")

            # Default settings (INSERT ON CONFLICT DO NOTHING)
            default_settings = {
                'PRICE_SCREENSHOT': 'ON',
                'DEFAULT_POST_FORMAT': 'hot_deal',
                'FLASH_POST_FORMAT': 'mega_loot',
                'bot_status': 'ON',
                'FLASH_INTERVAL': '3',
                'ROUND_WAIT': '15',
                'LONG_SLEEP': '60',
                'KEYWORDS_PER_ROUND': '4',
                'MIN_BUYERS_COUNT': '1000',
                'MAX_SCRAPE_PAGES': '3',
                'MAX_WORKERS': '2',
                'QUEUE_DELAY_POST': '15',
                'ALLOW_MISSING_BUYERS': 'OFF',
            }
            for key, value in default_settings.items():
                cur.execute(
                    "INSERT INTO settings (key, value) VALUES (%s, %s) ON CONFLICT (key) DO NOTHING",
                    (key, value),
                )
            conn.commit()

            # Synchronize PostgreSQL identity sequences
            _sync_pg_sequences(cur, conn)

            # Preload into FastCache
            preload_cache(conn)
            return
        finally:
            conn.close()

    from database import migrations
    migrations.run_migrations(DB_PATH)

    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t('''CREATE TABLE IF NOT EXISTS channel_deliveries (
            original_link TEXT NOT NULL,
            channel_id TEXT NOT NULL,
            delivered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (original_link, channel_id)
        )'''))

        # 1. Sent Deals Table (History record ke liye)
        cursor.execute(_t('''
            CREATE TABLE IF NOT EXISTS sent_deals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT,
                original_link TEXT UNIQUE,
                affiliate_link TEXT,
                category TEXT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        '''))

        # 2. Channels Table
        cursor.execute(_t('''
            CREATE TABLE IF NOT EXISTS channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id TEXT UNIQUE,
                channel_name TEXT
            )
        '''))

        # 3. Settings Table (API IDs aur Tokens ke liye)
        cursor.execute(_t('''
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        '''))

        # 4. Categories Table
        cursor.execute(_t('''
            CREATE TABLE IF NOT EXISTS categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT,
                keywords TEXT,
                min_discount INTEGER,
                priority TEXT DEFAULT 'MEDIUM'
            )
        '''))

        # 5. Flash Keywords Table (Ninja Sniper ke liye)
        cursor.execute(_t('''
            CREATE TABLE IF NOT EXISTS flash_keywords (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                keyword TEXT NOT NULL,
                min_discount INTEGER NOT NULL
            )
        '''))

        # 6. 🔒 Admin Users Table (Dashboard Login)
        cursor.execute(_t('''
            CREATE TABLE IF NOT EXISTS admin_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL
            )
        '''))

        # Default admin create karo agar nahi hai
        cursor.execute(_t("SELECT COUNT(*) FROM admin_users"))
        if cursor.fetchone()[0] == 0:
            # Generate and discard a random bootstrap password. New installations
            # must explicitly initialize credentials with reset_dashboard_login.py.
            default_hash = _hash_password(secrets.token_urlsafe(32))
            cursor.execute(_t("INSERT INTO admin_users (username, password_hash) VALUES (?, ?)"),
                           ("admin", default_hash))
            print("[INFO] Dashboard admin initialized. Run reset_dashboard_login.py before login.")

        if not engine.is_postgres():
            # Migrate older DBs that were created before priority column existed
            cursor.execute("PRAGMA table_info(categories)")
            category_columns = {row[1] for row in cursor.fetchall()}
            if 'priority' not in category_columns:
                cursor.execute("ALTER TABLE categories ADD COLUMN priority TEXT DEFAULT 'MEDIUM'")
            cursor.execute(
                "UPDATE categories SET priority='MEDIUM' WHERE priority IS NULL OR TRIM(priority)=''"
            )
            if 'post_format' not in category_columns:
                cursor.execute(
                    "ALTER TABLE categories ADD COLUMN post_format TEXT DEFAULT 'default'"
                )
            cursor.execute(
                "UPDATE categories SET post_format='default' WHERE post_format IS NULL OR TRIM(post_format)=''"
            )

            # Migrate older DBs that were created without product_image / post_type columns
            cursor.execute("PRAGMA table_info(sent_deals)")
            sent_columns = {row[1] for row in cursor.fetchall()}
            if 'product_image' not in sent_columns:
                cursor.execute("ALTER TABLE sent_deals ADD COLUMN product_image TEXT DEFAULT ''")
            if 'post_type' not in sent_columns:
                cursor.execute("ALTER TABLE sent_deals ADD COLUMN post_type TEXT DEFAULT 'normal'")

        # Default settings (INSERT OR IGNORE — restart par saved value overwrite nahi hogi)
        default_settings = {
            'PRICE_SCREENSHOT': 'ON',
            'DEFAULT_POST_FORMAT': 'hot_deal',
            'FLASH_POST_FORMAT': 'mega_loot',
            'bot_status': 'ON',
            'FLASH_INTERVAL': '3',
            'ROUND_WAIT': '15',
            'LONG_SLEEP': '60',
            'KEYWORDS_PER_ROUND': '4',
            # 🚀 V2: Priority Queue Architecture Settings
            'MIN_BUYERS_COUNT': '1000',       # Product page se buyers count check — Dashboard se change karo
            'MAX_SCRAPE_PAGES': '3',          # Ek keyword par max kitne pages check kare
            'MAX_WORKERS': '2',               # Kitne keywords ek saath parallel scrape hon (RAM ke hisaab se set karo)
            'QUEUE_DELAY_POST': '15',         # Queue se deal uthane ke baad kitne second ruke (Telegram spam protection)
            'ALLOW_MISSING_BUYERS': 'OFF',    # Agar buyers_count na mile toh deal accept kare ya nahi
        }
        for key, value in default_settings.items():
            cursor.execute(
                _t("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO NOTHING"),
                (key, value),
            )

        if not engine.is_postgres():
            # Performance indexes
            try:
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_sent_deals_link ON sent_deals(original_link)")
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_sent_deals_timestamp ON sent_deals(timestamp)")
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_settings_key ON settings(key)")
            except Exception:
                pass

        conn.commit()

        # Preload 30-day delivery receipts, categories, and settings into FastCache
        preload_cache(conn)
    finally:
        conn.close()


# --- CATEGORY PRIORITY HELPERS ---
VALID_PRIORITIES = ('HIGH', 'MEDIUM', 'LOW')

def normalize_priority(priority):
    value = (priority or 'MEDIUM').strip().upper()
    return value if value in VALID_PRIORITIES else 'MEDIUM'

def get_priority_weight(priority):
    priority = normalize_priority(priority)
    if priority == 'HIGH':
        return 4
    if priority == 'MEDIUM':
        return 2
    return 1

def _category_priority(cat):
    return cat[4] if len(cat) > 4 else 'MEDIUM'

def order_categories_by_priority(categories):
    """Return categories in deterministic HIGH → MEDIUM → LOW order."""
    return sorted(
        categories,
        key=lambda cat: get_priority_weight(_category_priority(cat)),
        reverse=True,
    )

def build_keyword_weights(categories):
    """Map each keyword to its highest priority weight across categories."""
    weights = {}
    for cat in categories:
        priority = _category_priority(cat)
        weight = get_priority_weight(priority)
        try:
            keywords = [k.strip().lower() for k in cat[2].split(',') if k.strip()]
        except (IndexError, TypeError):
            continue
        for keyword in keywords:
            weights[keyword] = max(weights.get(keyword, 1), weight)
    return weights

def pick_weighted_keyword(pool, keyword_weights):
    if not pool:
        return None
    weights = [keyword_weights.get(kw, 1) for kw in pool]
    return random.choices(pool, weights=weights, k=1)[0]

# --- 🔒 AUTH FUNCTIONS ---
def verify_admin(username, password):
    """Login check — returns True if credentials match"""
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("SELECT password_hash FROM admin_users WHERE username=?"), (username,))
        result = cursor.fetchone()
        if result and _check_password(password, result[0]):
            if not result[0].startswith(("$2a$", "$2b$", "$2y$")):
                upgrade_admin_password(username, password)
            return True
        return False
    finally:
        conn.close()

def update_admin_password(username, new_password):
    """Password change / reset with salted hash"""
    valid, message = validate_admin_password(new_password)
    if not valid:
        raise ValueError(message)
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("UPDATE admin_users SET password_hash=? WHERE username=?"),
                       (_hash_password(new_password), username))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()

def upgrade_admin_password(username, password):
    """Upgrade legacy unsalted hash to salted hash"""
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("UPDATE admin_users SET password_hash=? WHERE username=?"),
                       (_hash_password(password), username))
        conn.commit()
    finally:
        conn.close()

def get_admin_username():
    """Dashboard par dikhane ke liye current admin username"""
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("SELECT username FROM admin_users LIMIT 1"))
        result = cursor.fetchone()
        return result[0] if result else "admin"
    finally:
        conn.close()

# --- CATEGORIES FUNCTIONS ---
def add_category(name, keywords, min_discount, priority='MEDIUM', post_format='default'):
    from database import category_repository
    from database.cache import get_fast_cache
    priority_norm = normalize_priority(priority)
    weight = 80 if priority_norm == 'HIGH' else (20 if priority_norm == 'LOW' else 40)
    q_weight = 4 if priority_norm == 'HIGH' else (1 if priority_norm == 'LOW' else 2)
    fmt = (post_format or 'default').strip().lower()
    pf_mode = 'explicit' if fmt in ('hot_deal', 'mega_loot') else 'default'
    raw_variants = [k.strip() for k in keywords.split(',') if k.strip()] if keywords else []

    conn = _get_connection()
    try:
        cur = conn.cursor()
        cat_id = category_repository.add_category(
            name=name,
            parent_id=None,
            priority_weight=weight,
            search_role='group',
            search_text='',
            aliases=[],
            query_mode='exact',
            min_discount=int(min_discount),
            post_format=fmt,
            post_format_mode=pf_mode,
            quality_priority_weight=q_weight,
            keywords=keywords,
            variants=raw_variants,
            conn=conn,
        )
        cur.execute(_t("UPDATE categories SET priority=? WHERE id=?"), (priority_norm, cat_id))
        conn.commit()
        get_fast_cache().invalidate_categories()
        return cat_id
    finally:
        conn.close()

def get_all_categories():
    """Return (id, name, keywords, min_discount, priority, post_format)."""
    from database.cache import get_fast_cache
    cache = get_fast_cache()
    cached = cache.get_categories()
    if cached is not None:
        return [
            (
                c.get("id"),
                c.get("name"),
                c.get("keywords"),
                c.get("min_discount"),
                c.get("priority", "MEDIUM"),
                c.get("post_format", "default"),
            )
            for c in cached
        ]

    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("""
            SELECT id, name, keywords, min_discount,
                   COALESCE(NULLIF(TRIM(priority), ''), 'MEDIUM') AS priority,
                   COALESCE(NULLIF(TRIM(post_format), ''), 'default') AS post_format
            FROM categories
            ORDER BY id
        """))
        rows = cursor.fetchall()
        cat_list = [
            {
                "id": r[0],
                "name": r[1],
                "keywords": r[2],
                "min_discount": r[3],
                "priority": r[4],
                "post_format": r[5] if len(r) > 5 else "default",
            }
            for r in rows
        ]
        cache.set_categories(cat_list)
        return rows
    finally:
        conn.close()

def update_category_priority(name, priority):
    from database.cache import get_fast_cache
    priority_norm = normalize_priority(priority)
    weight = 80 if priority_norm == 'HIGH' else (20 if priority_norm == 'LOW' else 40)
    q_weight = 4 if priority_norm == 'HIGH' else (1 if priority_norm == 'LOW' else 2)
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("SELECT id FROM categories WHERE name=?"), (name,))
        row = cursor.fetchone()
        if row:
            from database import category_repository
            category_repository.update_category(
                cat_id=row[0],
                priority_weight=weight,
                quality_priority_weight=q_weight,
                conn=conn,
            )
            cursor.execute(_t("UPDATE categories SET priority=? WHERE id=?"), (priority_norm, row[0]))
            conn.commit()
            get_fast_cache().invalidate_categories()
    finally:
        conn.close()

def delete_category(cat_id):
    from database import category_repository
    from database.cache import get_fast_cache
    conn = _get_connection()
    try:
        category_repository.delete_category(cat_id, delete_subtree=True, conn=conn)
        conn.commit()
        get_fast_cache().invalidate_categories()
    finally:
        conn.close()

def update_category(cat_id, name, keywords, min_discount, priority='MEDIUM', post_format='default'):
    from database import category_repository
    from database.cache import get_fast_cache
    priority_norm = normalize_priority(priority)
    weight = 80 if priority_norm == 'HIGH' else (20 if priority_norm == 'LOW' else 40)
    q_weight = 4 if priority_norm == 'HIGH' else (1 if priority_norm == 'LOW' else 2)
    fmt = (post_format or 'default').strip().lower()
    pf_mode = 'explicit' if fmt in ('hot_deal', 'mega_loot') else 'default'
    raw_variants = [k.strip() for k in keywords.split(',') if k.strip()] if keywords else []

    conn = _get_connection()
    try:
        cur = conn.cursor()
        category_repository.update_category(
            cat_id=cat_id,
            name=name,
            priority_weight=weight,
            min_discount=int(min_discount),
            post_format=fmt,
            post_format_mode=pf_mode,
            quality_priority_weight=q_weight,
            keywords=keywords,
            conn=conn,
        )
        cur.execute(_t("UPDATE categories SET priority=? WHERE id=?"), (priority_norm, cat_id))
        conn.commit()
        get_fast_cache().invalidate_categories()
    finally:
        conn.close()

# --- FLASH SNIPER FUNCTIONS ---
def add_flash_keyword(keyword, min_discount):
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("INSERT INTO flash_keywords (keyword, min_discount) VALUES (?, ?)"),
                       (keyword, min_discount))
        conn.commit()
    finally:
        conn.close()

def get_all_flash_keywords():
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("SELECT * FROM flash_keywords"))
        keywords = cursor.fetchall()
        return keywords
    finally:
        conn.close()

def delete_flash_keyword(keyword_id):
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("DELETE FROM flash_keywords WHERE id = ?"), (keyword_id,))
        conn.commit()
    finally:
        conn.close()

def update_flash_keyword(keyword_id, keyword, min_discount):
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("UPDATE flash_keywords SET keyword=?, min_discount=? WHERE id=?"),
                       (keyword, min_discount, keyword_id))
        conn.commit()
    finally:
        conn.close()


# --- UTILITY FUNCTIONS ---
def get_total_deals_count():
    from database.cache import get_fast_cache
    cache = get_fast_cache()
    if engine.is_postgres():
        cached = cache.get_setting("_total_deals_count")
        if cached is not None:
            return int(cached)
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("SELECT COUNT(*) FROM sent_deals"))
        count = cursor.fetchone()[0]
        if engine.is_postgres():
            cache.set_setting("_total_deals_count", count, ttl=10.0)
        return count
    finally:
        conn.close()

def get_recent_deals(limit=20):
    """Recent deals for dashboard display (newest first)"""
    from database.cache import get_fast_cache
    cache = get_fast_cache()
    cache_key = f"_recent_deals_{limit}"
    if engine.is_postgres():
        cached = cache.get_setting(cache_key)
        if cached is not None:
            return cached
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("SELECT id, title, affiliate_link, category, timestamp, post_type, product_image FROM sent_deals ORDER BY id DESC LIMIT ?"), (limit,))
        deals = cursor.fetchall()
        if engine.is_postgres():
            cache.set_setting(cache_key, deals, ttl=5.0)
        return deals
    finally:
        conn.close()

def get_all_deals_history(page=1, per_page=50):
    """Paginated deal history for the Post History tab (newest first)."""
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("SELECT COUNT(*) FROM sent_deals"))
        total = cursor.fetchone()[0]
        offset = (page - 1) * per_page
        cursor.execute(
            _t(
                "SELECT id, title, original_link, affiliate_link, category, timestamp, post_type, product_image "
                "FROM sent_deals ORDER BY id DESC LIMIT ? OFFSET ?"
            ),
            (per_page, offset)
        )
        deals = cursor.fetchall()
        total_pages = max(1, (total + per_page - 1) // per_page)
        return deals, total, total_pages, page
    finally:
        conn.close()

def get_deals_today_count():
    """Aaj kitni deals post hui"""
    from database.cache import get_fast_cache
    cache = get_fast_cache()
    if engine.is_postgres():
        cached = cache.get_setting("_deals_today_count")
        if cached is not None:
            return int(cached)
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("SELECT COUNT(*) FROM sent_deals WHERE DATE(timestamp) = DATE('now')"))
        count = cursor.fetchone()[0]
        if engine.is_postgres():
            cache.set_setting("_deals_today_count", count, ttl=10.0)
        return count
    finally:
        conn.close()

def clear_all_deals():
    from database.cache import get_fast_cache
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("DELETE FROM sent_deals"))
        cursor.execute(_t("DELETE FROM channel_deliveries"))
        conn.commit()
        get_fast_cache().reset()
    finally:
        conn.close()

def delete_oldest_deals(count=50):
    """Delete the oldest N deals from sent_deals (gradual cleanup)."""
    from database.cache import get_fast_cache
    from database.outbox import extract_product_key

    cache = get_fast_cache()
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("SELECT original_link FROM sent_deals ORDER BY id ASC LIMIT ?"), (count,))
        deleted_links = [r[0] for r in cursor.fetchall() if r[0]]

        cursor.execute(_t('''DELETE FROM channel_deliveries WHERE original_link IN (
            SELECT original_link FROM sent_deals ORDER BY id ASC LIMIT ?
        )'''), (count,))
        cursor.execute(_t("""
            DELETE FROM sent_deals WHERE id IN (
                SELECT id FROM sent_deals ORDER BY id ASC LIMIT ?
            )
        """), (count,))
        deleted_count = cursor.rowcount
        conn.commit()

        for link in deleted_links:
            pkey = extract_product_key(link)
            cursor.execute(_t("SELECT 1 FROM delivery_receipts WHERE product_key=? LIMIT 1"), (pkey,))
            if not cursor.fetchone():
                with cache._lock:
                    cache._dedup._receipts.pop(pkey, None)
                    cache._dedup._receipts.pop(link, None)

        return deleted_count
    finally:
        conn.close()

def is_link_already_sent(original_link):
    from database.cache import get_fast_cache
    from database.outbox import extract_product_key

    pkey = extract_product_key(original_link)
    cache = get_fast_cache()

    # In PostgreSQL mode: zero-network scraping rule (authoritative in-memory cache)
    if engine.is_postgres():
        chans = cache.get_setting("_active_channels")
        if chans:
            channel_ids = [str(ch[0] if isinstance(ch, (list, tuple)) else ch) for ch in chans]
            if any(cache.is_delivered(pkey, ch_id) for ch_id in channel_ids):
                return all(cache.is_delivered(pkey, ch_id) for ch_id in channel_ids)
            return cache.is_delivered(pkey, "")
        return cache.is_delivered(pkey, "")

    # In SQLite mode: check cache first, then fallback to DB
    channels = get_all_channels()
    if channels:
        channel_ids = [str(ch[0] if isinstance(ch, (list, tuple)) else ch) for ch in channels]
        if any(cache.is_delivered(pkey, ch_id) for ch_id in channel_ids):
            if all(cache.is_delivered(pkey, ch_id) for ch_id in channel_ids):
                return True
        elif cache.is_delivered(pkey, ""):
            return True
    else:
        if cache.is_delivered(pkey, ""):
            return True

    conn = _get_connection()
    try:
        cursor = conn.cursor()

        # 1. Check permanent delivery receipts using canonical product_key
        cursor.execute(_t('SELECT channel_id FROM delivery_receipts WHERE product_key=?'), (pkey,))
        delivered = {str(row[0]) for row in cursor.fetchall()}

        # 2. Also check channel_deliveries by original_link for legacy compatibility
        cursor.execute(_t('SELECT channel_id FROM channel_deliveries WHERE original_link=?'), (original_link,))
        delivered.update(str(row[0]) for row in cursor.fetchall())

        if delivered:
            cursor.execute(_t('SELECT channel_id FROM channels'))
            ch_set = {str(row[0]) for row in cursor.fetchall()}
            is_sent = bool(ch_set) and ch_set.issubset(delivered)
            if is_sent:
                for ch_id in delivered:
                    cache.record_delivery(pkey, ch_id)
            return is_sent

        cursor.execute(_t("SELECT id FROM sent_deals WHERE original_link=?"), (original_link,))
        if cursor.fetchone() is not None:
            cache.record_delivery(pkey, "")
            return True
        return False
    except Exception:
        # Missing or unreadable duplicate state must hold publication rather than assume 'not delivered'
        return True
    finally:
        conn.close()

def save_deal(title, original_link, affiliate_link, category="General", product_image="", post_type="normal", channel_id=None):
    from database.cache import get_fast_cache
    from database.outbox import extract_product_key

    pkey = extract_product_key(original_link)
    cache = get_fast_cache()
    if channel_id:
        cache.record_delivery(pkey, str(channel_id))
    else:
        cache.record_delivery(pkey, "")

    try:
        conn = _get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                _t("INSERT INTO sent_deals (title, original_link, affiliate_link, category, product_image, post_type) VALUES (?, ?, ?, ?, ?, ?)"),
                (title, original_link, affiliate_link, category, product_image, post_type)
            )
            conn.commit()
        finally:
            conn.close()
    except DBIntegrityErrors:
        pass



def delivered_channels(original_link):
    conn = _get_connection()
    try:
        from database.outbox import extract_product_key
        pkey = extract_product_key(original_link)
        delivered = set()
        try:
            cursor = conn.cursor()
            cursor.execute(_t('SELECT channel_id FROM delivery_receipts WHERE product_key=?'), (pkey,))
            for row in cursor.fetchall():
                delivered.add(str(row[0]))
        except Exception:
            pass

        try:
            cursor = conn.cursor()
            cursor.execute(_t('SELECT channel_id FROM channel_deliveries WHERE original_link=?'), (original_link,))
            for row in cursor.fetchall():
                delivered.add(str(row[0]))
        except Exception:
            pass

        return delivered
    finally:
        conn.close()


def record_channel_delivery(original_link, channel_id):
    from database.cache import get_fast_cache
    from database.outbox import extract_product_key

    pkey = extract_product_key(original_link)
    cache = get_fast_cache()
    cache.record_delivery(pkey, str(channel_id))

    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            _t('INSERT INTO channel_deliveries (original_link, channel_id) VALUES (?, ?) ON CONFLICT DO NOTHING'),
            (original_link, str(channel_id))
        )
        conn.commit()
    except DBIntegrityErrors:
        pass
    finally:
        conn.close()

# --- SETTINGS FUNCTIONS ---
def get_setting(key, default_value=None):
    from database.cache import get_fast_cache
    cache = get_fast_cache()
    if engine.is_postgres():
        val = cache.get_setting(key)
        if val is not None:
            return val

    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("SELECT value FROM settings WHERE key=?"), (key,))
        result = cursor.fetchone()
        if result:
            val = result[0]
            if engine.is_postgres():
                cache.set_setting(key, val)
            return val
        # Backwards compatibility migration fallback for rating count
        if key == 'MIN_RATING_COUNT':
            cursor.execute(_t("SELECT value FROM settings WHERE key='MIN_BUYERS_COUNT'"))
            r = cursor.fetchone()
            if r:
                return r[0]
        elif key == 'ALLOW_MISSING_RATINGS':
            cursor.execute(_t("SELECT value FROM settings WHERE key='ALLOW_MISSING_BUYERS'"))
            r = cursor.fetchone()
            if r:
                return r[0]
        return default_value
    finally:
        conn.close()

def update_setting(key, value):
    from database.cache import get_fast_cache
    cache = get_fast_cache()
    cache.set_setting(key, str(value))
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            _t("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value"),
            (key, str(value))
        )
        conn.commit()
        return True
    finally:
        conn.close()


def set_runtime_state(key, value, *, now=None):
    """Store runtime state progress, deadlines, or heartbeats in runtime_state table."""
    if now is None:
        now = time.time()
    conn = _get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            _t("INSERT INTO runtime_state (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at"),
            (str(key), str(value), float(now)),
        )
        conn.commit()
    finally:
        conn.close()


def get_runtime_state(key, default=None):
    """Retrieve runtime state progress or deadline."""
    conn = _get_connection()
    try:
        cur = conn.cursor()
        cur.execute(_t("SELECT value FROM runtime_state WHERE key=?"), (str(key),))
        row = cur.fetchone()
        return row[0] if row else default
    finally:
        conn.close()


def normalize_price_screenshot_setting(value):
    """Always store ON or OFF in database."""
    return 'ON' if str(value or '').strip().upper() == 'ON' else 'OFF'

# --- CHANNEL FUNCTIONS ---
def add_channel(channel_id, channel_name):
    try:
        conn = _get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(_t("INSERT INTO channels (channel_id, channel_name) VALUES (?, ?)"), (str(channel_id), channel_name))
            conn.commit()
            try:
                from database.cache import get_fast_cache
                cursor.execute(_t("SELECT channel_id, channel_name FROM channels"))
                chans = cursor.fetchall()
                get_fast_cache().set_setting("_active_channels", chans)
            except Exception:
                pass
            return True
        finally:
            conn.close()
    except DBIntegrityErrors:
        return False

def get_all_channels():
    from database.cache import get_fast_cache
    cache = get_fast_cache()
    if engine.is_postgres():
        chans = cache.get_setting("_active_channels")
        if chans is not None:
            return chans

    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("SELECT channel_id, channel_name FROM channels"))
        results = cursor.fetchall()
        if engine.is_postgres():
            cache.set_setting("_active_channels", results)
        return results
    finally:
        conn.close()

def delete_channel(channel_id):
    conn = _get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(_t("DELETE FROM channels WHERE channel_id=?"), (str(channel_id),))
        conn.commit()
        try:
            from database.cache import get_fast_cache
            cursor.execute(_t("SELECT channel_id, channel_name FROM channels"))
            chans = cursor.fetchall()
            get_fast_cache().set_setting("_active_channels", chans)
        except Exception:
            pass
    finally:
        conn.close()

