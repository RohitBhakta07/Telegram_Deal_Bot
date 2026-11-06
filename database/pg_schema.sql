-- PostgreSQL Baseline Schema DDL at Schema Version 4 for Telegram Deal Bot
-- Dual-Engine Supabase Backend Specification

-- 1. Schema version tracking
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY,
    applied_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    description TEXT
);

-- 2. Dashboard admin authentication
CREATE TABLE IF NOT EXISTS admin_users (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT DEFAULT 'admin'
);

-- 3. Centralized runtime key-value settings and encrypted credentials
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE INDEX IF NOT EXISTS idx_settings_key ON settings(key);

-- 4. Telegram broadcasting channels
CREATE TABLE IF NOT EXISTS channels (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    channel_id TEXT UNIQUE,
    channel_name TEXT
);

-- 5. Flash sniper keywords and discount thresholds
CREATE TABLE IF NOT EXISTS flash_keywords (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    keyword TEXT NOT NULL,
    min_discount INTEGER NOT NULL
);

-- 6. Historical posted deals log
CREATE TABLE IF NOT EXISTS sent_deals (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    title TEXT,
    original_link TEXT UNIQUE,
    affiliate_link TEXT,
    category TEXT,
    timestamp TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    product_image TEXT DEFAULT '',
    post_type TEXT DEFAULT 'normal'
);
CREATE INDEX IF NOT EXISTS idx_sent_deals_link ON sent_deals(original_link);
CREATE INDEX IF NOT EXISTS idx_sent_deals_timestamp ON sent_deals(timestamp);

-- 7. Legacy channel deliveries log
CREATE TABLE IF NOT EXISTS channel_deliveries (
    original_link TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    delivered_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (original_link, channel_id)
);

-- 8. Durable outbox job queue
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    product_key TEXT NOT NULL,
    original_url TEXT NOT NULL,
    kind TEXT NOT NULL,
    priority INTEGER NOT NULL,
    payload TEXT NOT NULL,
    state TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    verified_at DOUBLE PRECISION NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL,
    next_attempt_at DOUBLE PRECISION NOT NULL,
    attempt_count INTEGER DEFAULT 0,
    last_error_code TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_state_prio_next ON jobs(state, priority, next_attempt_at);
CREATE INDEX IF NOT EXISTS idx_jobs_product_key ON jobs(product_key);

-- 9. Outbox per-channel delivery targets
CREATE TABLE IF NOT EXISTS job_channels (
    job_id TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    state TEXT NOT NULL,
    attempt_count INTEGER DEFAULT 0,
    attempted_at DOUBLE PRECISION,
    next_attempt_at DOUBLE PRECISION,
    last_error TEXT,
    message_ids TEXT,
    media_group_id TEXT,
    PRIMARY KEY (job_id, channel_id),
    FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
);

-- 10. Canonical delivery receipts for fast deduplication
CREATE TABLE IF NOT EXISTS delivery_receipts (
    product_key TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    job_id TEXT,
    delivered_at DOUBLE PRECISION NOT NULL,
    message_ids TEXT,
    media_group_id TEXT,
    evidence_kind TEXT NOT NULL,
    PRIMARY KEY (product_key, channel_id)
);
CREATE INDEX IF NOT EXISTS idx_delivery_receipts_delivered_at ON delivery_receipts(delivered_at DESC);
CREATE INDEX IF NOT EXISTS idx_delivery_receipts_channel ON delivery_receipts(channel_id);

-- 11. API and Telegram credential check health history
CREATE TABLE IF NOT EXISTS credential_checks (
    credential_key TEXT PRIMARY KEY,
    version INTEGER NOT NULL DEFAULT 1,
    state TEXT NOT NULL,
    checked_at DOUBLE PRECISION NOT NULL,
    sanitized_code TEXT
);

-- 12. Distributed worker heartbeats and scheduler deadlines
CREATE TABLE IF NOT EXISTS runtime_state (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_at DOUBLE PRECISION NOT NULL
);

-- 13. Immutable operator action audit log
CREATE TABLE IF NOT EXISTS audit_events (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    timestamp DOUBLE PRECISION NOT NULL,
    admin_identity TEXT NOT NULL,
    action TEXT NOT NULL,
    entity_id TEXT,
    sanitized_reason TEXT
);

-- 14. Hierarchical category tree
CREATE TABLE IF NOT EXISTS categories (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name TEXT NOT NULL,
    keywords TEXT,
    min_discount INTEGER DEFAULT 20,
    priority TEXT DEFAULT 'MEDIUM',
    post_format TEXT DEFAULT 'default',
    parent_id BIGINT DEFAULT NULL REFERENCES categories(id) ON DELETE CASCADE,
    enabled INTEGER NOT NULL DEFAULT 1,
    children_enabled INTEGER NOT NULL DEFAULT 1,
    priority_weight INTEGER DEFAULT NULL,
    search_role TEXT NOT NULL DEFAULT 'group',
    search_text TEXT DEFAULT '',
    aliases TEXT DEFAULT '[]',
    query_mode TEXT NOT NULL DEFAULT 'compose',
    quality_priority_weight INTEGER NOT NULL DEFAULT 2,
    post_format_mode TEXT NOT NULL DEFAULT 'inherit'
);
CREATE INDEX IF NOT EXISTS idx_categories_parent ON categories(parent_id);
CREATE INDEX IF NOT EXISTS idx_categories_enabled ON categories(enabled);

-- 15. Search query variants derived from categories
CREATE TABLE IF NOT EXISTS category_query_variants (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    category_id BIGINT NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    query_text TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cat_variants_cat ON category_query_variants(category_id);

-- 16. Deficit round-robin scheduling weights for sibling categories
CREATE TABLE IF NOT EXISTS category_sibling_state (
    category_id BIGINT PRIMARY KEY REFERENCES categories(id) ON DELETE CASCADE,
    parent_id BIGINT,
    credit DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    tie_order INTEGER NOT NULL DEFAULT 0,
    last_selected_at DOUBLE PRECISION DEFAULT 0.0
);
CREATE INDEX IF NOT EXISTS idx_sibling_state_parent ON category_sibling_state(parent_id);

-- 17. Cooldown and backoff state per category
CREATE TABLE IF NOT EXISTS category_attempt_state (
    category_id BIGINT PRIMARY KEY REFERENCES categories(id) ON DELETE CASCADE,
    last_attempt_at DOUBLE PRECISION DEFAULT 0.0,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER NOT NULL DEFAULT 0,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    cooldown_until DOUBLE PRECISION NOT NULL DEFAULT 0.0
);

-- 18. Normalized search tasks and coordination
CREATE TABLE IF NOT EXISTS search_tasks (
    id TEXT PRIMARY KEY,
    query TEXT NOT NULL,
    normalized_query TEXT NOT NULL,
    contributor_ids TEXT NOT NULL,
    selected_owner_id BIGINT NOT NULL,
    reason TEXT NOT NULL,
    tree_revision INTEGER NOT NULL,
    state TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    next_attempt_at DOUBLE PRECISION NOT NULL,
    last_error TEXT,
    result_payload TEXT
);
CREATE INDEX IF NOT EXISTS idx_search_tasks_state_next ON search_tasks(state, next_attempt_at);
CREATE INDEX IF NOT EXISTS idx_search_tasks_norm_query ON search_tasks(normalized_query);

-- 19. Category tree metadata and revision tracking
CREATE TABLE IF NOT EXISTS tree_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL
);

-- 20. Atomic publication claims preventing concurrent posting
CREATE TABLE IF NOT EXISTS publication_claims (
    product_key TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    state TEXT NOT NULL,
    claimed_at DOUBLE PRECISION NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    last_error TEXT,
    PRIMARY KEY (product_key, channel_id)
);
CREATE INDEX IF NOT EXISTS idx_claims_job ON publication_claims(job_id);
CREATE INDEX IF NOT EXISTS idx_claims_state ON publication_claims(state);

-- 21. Per-variant scrape attempt and success metrics
CREATE TABLE IF NOT EXISTS search_target_state (
    target_key TEXT PRIMARY KEY,
    last_attempt_at DOUBLE PRECISION NOT NULL DEFAULT 0,
    last_success_at DOUBLE PRECISION NOT NULL DEFAULT 0
);

-- 22. Search task payload context
CREATE TABLE IF NOT EXISTS search_task_context (
    task_id TEXT PRIMARY KEY REFERENCES search_tasks(id) ON DELETE CASCADE,
    payload TEXT NOT NULL
);

-- Baseline Version 4 Seed
INSERT INTO schema_version (version, description)
VALUES (4, 'Supabase baseline at Schema Version 4')
ON CONFLICT (version) DO NOTHING;
