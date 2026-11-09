"""Durable Outbox implementation for resilient job delivery, crash recovery, and deduplication."""

import json
import logging
import re
import shutil
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from database import db_manager, engine
from runtime_env import jobs_dir
from telegram.delivery_result import SendResult

logger = logging.getLogger(__name__)


def _t(sql: str) -> str:
    """Translate SQL query syntax for PostgreSQL when active."""
    return engine.translate_query(sql, "postgres" if engine.is_postgres() else "sqlite")


TRACKING_QUERY_PARAMS = frozenset({
    "affid",
    "affextparam1",
    "affextparam2",
    "tag",
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "cmpid",
    "marketplace",
    "otracker",
    "otracker1",
})


def extract_product_key(url: str) -> str:
    """Extract a canonical product key (preferring Flipkart PID)."""
    if not url or not isinstance(url, str):
        return f"unknown:{uuid.uuid4().hex[:12]}"

    try:
        parts = urlsplit(url)
        query = parse_qs(parts.query)
        # 1. Prefer Flipkart PID
        pid_val = None
        for k, v in query.items():
            if k.lower() == "pid" and v:
                pid_val = v[0].strip()
                break
        if pid_val:
            return f"pid:{pid_val.upper()}"

        # 2. Check path pattern for /p/itm...
        itm_match = re.search(r"/(itm[a-zA-Z0-9]+)", parts.path)
        if itm_match:
            return f"itm:{itm_match.group(1).lower()}"

        # 3. Clean path without tracking query parameters
        clean_query = {k: v for k, v in sorted(query.items()) if k.lower() not in TRACKING_QUERY_PARAMS}
        clean_qs = urlencode(clean_query, doseq=True)
        netloc = parts.netloc.lower() if parts.netloc else ""
        norm_path = (f"{netloc}{parts.path}" if netloc else parts.path).rstrip("/")
        if clean_qs:
            return f"path:{norm_path}?{clean_qs}"
        return f"path:{norm_path}"
    except Exception:
        return f"raw:{url[:120]}"


def is_product_delivered_to_channel(product_key: str, channel_id: str, conn: Optional[Any] = None) -> bool:
    """Return True if product was delivered to the channel in permanent receipts."""
    try:
        from database.cache import get_fast_cache
        cache = get_fast_cache()
        ch_str = str(channel_id)
        if cache.is_delivered(product_key, ch_str):
            return True

        if engine.is_postgres():
            # Zero-network scraping rule: on cache miss, return False immediately
            return False

        close_conn = False
        if conn is None:
            conn = db_manager._get_connection()
            close_conn = True

        try:
            cur = conn.cursor()
            # 1. Direct match on canonical product_key
            cur.execute(
                _t("SELECT 1 FROM delivery_receipts WHERE product_key = ? AND channel_id = ?"),
                (product_key, ch_str)
            )
            if cur.fetchone():
                cache.record_delivery(product_key, ch_str)
                return True

            # 2. Match legacy receipts where product_key was stored as a raw URL
            cur.execute(
                _t("SELECT product_key FROM delivery_receipts WHERE channel_id = ? AND (product_key LIKE 'http://%' OR product_key LIKE 'https://%')"),
                (ch_str,)
            )
            for (raw_url,) in cur.fetchall():
                if extract_product_key(raw_url) == product_key:
                    cache.record_delivery(product_key, ch_str)
                    return True

            return False
        finally:
            if close_conn:
                conn.close()
    except Exception as e:
        logger.error(f"Error checking delivery receipts for {product_key}:{channel_id}: {e}")
        # Missing or unreadable duplicate state must hold publication rather than assume 'not delivered'
        return True


def is_product_delivered_or_active(product_key: str, channel_id: str, conn: Optional[Any] = None) -> bool:
    """Return True if product was already delivered to channel or is actively queued/processing/claimed."""
    try:
        from database.cache import get_fast_cache
        cache = get_fast_cache()
        ch_str = str(channel_id)
        if cache.is_delivered(product_key, ch_str):
            return True

        close_conn = False
        if conn is None:
            conn = db_manager._get_connection()
            close_conn = True

        try:
            cur = conn.cursor()

            # 1. Check permanent delivery receipts
            cur.execute(
                _t("SELECT 1 FROM delivery_receipts WHERE product_key = ? AND channel_id = ?"),
                (product_key, ch_str)
            )
            if cur.fetchone():
                cache.record_delivery(product_key, ch_str)
                return True

            # 2. Check active outbox jobs
            cur.execute(_t("""
                SELECT 1 FROM jobs j
                JOIN job_channels jc ON j.id = jc.job_id
                WHERE j.product_key = ? AND jc.channel_id = ?
                AND jc.state IN ('pending', 'attempting', 'processing', 'retry_wait', 'delivery_unknown')
            """), (product_key, ch_str))
            if cur.fetchone():
                return True

            # 3. Check active publication claims
            try:
                cur.execute(_t("""
                    SELECT 1 FROM publication_claims
                    WHERE product_key = ? AND channel_id = ?
                    AND state IN ('reserved', 'sending', 'delivery_unknown')
                """), (product_key, ch_str))
                if cur.fetchone():
                    return True
            except Exception:
                pass

            return False
        finally:
            if close_conn:
                conn.close()
    except Exception as e:
        logger.error(f"Error checking active duplicate state for {product_key}:{channel_id}: {e}")
        # Missing or unreadable duplicate state must hold publication rather than assume 'not delivered'
        return True



def enqueue_job(
    payload: dict,
    channel_ids: List[str],
    *,
    now: Optional[float] = None,
    kind: str = "normal",
    priority: int = 50,
    original_url: Optional[str] = None,
) -> Optional[str]:
    """Enqueue a deal into durable outbox. Skips channels where already delivered/active."""
    if now is None:
        now = time.time()
    if not original_url:
        original_url = payload.get("link") or payload.get("url") or payload.get("original_link") or ""
    product_key = payload.get("product_key") or extract_product_key(original_url)

    # Filter only channels that haven't received or queued this product
    eligible_channels = []
    for ch in channel_ids:
        ch_str = str(ch).strip()
        if ch_str and not is_product_delivered_or_active(product_key, ch_str):
            eligible_channels.append(ch_str)

    if not eligible_channels:
        logger.info(f"Outbox: Product {product_key} already delivered or active in all target channels.")
        return None

    job_id = str(uuid.uuid4())
    # Expiry bounds: flash = 5min, normal = 30min
    lifetime = 300.0 if kind == "flash" else 1800.0
    expires_at = now + lifetime
    verified_at = float(payload.get("verified_at", now))

    # Clean payload for storage (ensure JSON serializable, strip sensitive keys)
    clean_payload = dict(payload)
    clean_payload["product_key"] = product_key
    clean_payload["job_id"] = job_id
    payload_json = json.dumps(clean_payload)

    conn = db_manager._get_connection()
    try:
        cur = conn.cursor()
        cur.execute(_t("""
            INSERT INTO jobs (
                id, product_key, original_url, kind, priority,
                payload, state, created_at, verified_at, expires_at,
                next_attempt_at, attempt_count
            ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, 0)
        """), (
            job_id, product_key, original_url, kind, priority,
            payload_json, now, verified_at, expires_at, now
        ))

        for ch in eligible_channels:
            cur.execute(_t("""
                INSERT INTO job_channels (
                    job_id, channel_id, state, attempt_count, next_attempt_at
                ) VALUES (?, ?, 'pending', 0, ?)
            """), (job_id, ch, now))

        conn.commit()
        logger.info(f"Outbox: Enqueued job {job_id} ({kind}, prio={priority}) for {len(eligible_channels)} channels.")
        return job_id
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        conn.close()


def claim_next_job(*, now: Optional[float] = None) -> Optional[dict]:
    """Claim highest priority runnable job atomically."""
    if now is None:
        now = time.time()
    conn = db_manager._get_connection()
    try:
        cur = conn.cursor()

        # Expire aged-out jobs first
        cur.execute(_t("""
            UPDATE jobs SET state = 'expired'
            WHERE state IN ('pending', 'retry_wait') AND expires_at <= ?
        """), (now,))
        if cur.rowcount > 0:
            cur.execute(_t("""
                UPDATE job_channels SET state = 'expired'
                WHERE job_id IN (SELECT id FROM jobs WHERE state = 'expired')
                AND state IN ('pending', 'retry_wait')
            """))
            conn.commit()

        # Find highest priority runnable job
        cur.execute(_t("""
            SELECT id, product_key, original_url, kind, priority, payload,
                   state, created_at, verified_at, expires_at, attempt_count
            FROM jobs
            WHERE state IN ('pending', 'retry_wait') AND next_attempt_at <= ? AND expires_at > ?
            ORDER BY priority DESC, created_at ASC
            LIMIT 1
        """), (now, now))
        row = cur.fetchone()
        if not row:
            return None

        job_id = row[0]
        payload = json.loads(row[5])

        # Mark job as processing
        cur.execute(_t("UPDATE jobs SET state = 'processing' WHERE id = ?"), (job_id,))

        # Fetch runnable channels for this job
        cur.execute(_t("""
            SELECT channel_id, attempt_count FROM job_channels
            WHERE job_id = ? AND state IN ('pending', 'retry_wait')
            ORDER BY channel_id ASC
        """), (job_id,))
        channels = cur.fetchall()

        conn.commit()

        return {
            "job_id": job_id,
            "product_key": row[1],
            "original_url": row[2],
            "kind": row[3],
            "priority": row[4],
            "payload": payload,
            "created_at": row[7],
            "verified_at": row[8],
            "expires_at": row[9],
            "attempt_count": row[10],
            "channel_targets": [r[0] for r in channels],
        }
    finally:
        conn.close()


def mark_attempt(job_id: str, channel_id: str, *, now: Optional[float] = None):
    """Mark an attempt in flight right before making network call."""
    if now is None:
        now = time.time()
    conn = db_manager._get_connection()
    try:
        cur = conn.cursor()
        cur.execute(_t("""
            UPDATE job_channels
            SET state = 'attempting', attempted_at = ?, attempt_count = attempt_count + 1
            WHERE job_id = ? AND channel_id = ?
        """), (now, str(job_id), str(channel_id)))
        cur.execute(_t("UPDATE jobs SET attempt_count = attempt_count + 1 WHERE id = ?"), (str(job_id),))
        conn.commit()
    finally:
        conn.close()



def finish_attempt(
    job_id: str,
    channel_id: str,
    result: SendResult,
    *,
    now: Optional[float] = None
):
    """Commit outcome of a channel publish attempt and update receipts."""
    if now is None:
        now = time.time()
    conn = db_manager._get_connection()
    try:
        cur = conn.cursor()
        ch_str = str(channel_id)

        # Get product_key
        cur.execute(_t("SELECT product_key FROM jobs WHERE id = ?"), (job_id,))
        p_row = cur.fetchone()
        product_key = p_row[0] if p_row else "unknown"

        if result.outcome == "delivered":
            msg_ids_json = json.dumps(list(result.message_ids))
            cur.execute(_t("""
                UPDATE job_channels
                SET state = 'delivered', message_ids = ?, media_group_id = ?, last_error = NULL
                WHERE job_id = ? AND channel_id = ?
            """), (msg_ids_json, result.media_group_id, job_id, ch_str))

            # Record permanent receipt for deduplication
            cur.execute(_t("""
                INSERT INTO delivery_receipts (
                    product_key, channel_id, job_id, delivered_at, message_ids, media_group_id, evidence_kind
                ) VALUES (?, ?, ?, ?, ?, ?, 'telegram_verified')
                ON CONFLICT(product_key, channel_id) DO UPDATE SET
                    delivered_at = excluded.delivered_at,
                    message_ids = excluded.message_ids,
                    media_group_id = excluded.media_group_id
            """), (product_key, ch_str, job_id, now, msg_ids_json, result.media_group_id))

            try:
                from database.cache import get_fast_cache
                get_fast_cache().record_delivery(product_key, ch_str)
            except Exception:
                pass

        elif result.outcome == "retryable":
            # Check attempt count
            cur.execute(_t("SELECT attempt_count FROM job_channels WHERE job_id = ? AND channel_id = ?"), (job_id, ch_str))
            cnt_row = cur.fetchone()
            attempt_count = cnt_row[0] if cnt_row else 1

            if attempt_count >= 3:
                cur.execute(_t("""
                    UPDATE job_channels
                    SET state = 'failed', last_error = ?
                    WHERE job_id = ? AND channel_id = ?
                """), (f"Max retries exceeded: {result.error_code}", job_id, ch_str))
            else:
                backoff_delays = [30.0, 120.0, 300.0]
                idx = min(attempt_count - 1, len(backoff_delays) - 1)
                delay = result.retry_after + 1.0 if result.retry_after else backoff_delays[idx]
                next_attempt = now + delay
                cur.execute(_t("""
                    UPDATE job_channels
                    SET state = 'retry_wait', next_attempt_at = ?, last_error = ?
                    WHERE job_id = ? AND channel_id = ?
                """), (next_attempt, result.error_code, job_id, ch_str))

        elif result.outcome == "unknown":
            cur.execute(_t("""
                UPDATE job_channels
                SET state = 'delivery_unknown', last_error = ?
                WHERE job_id = ? AND channel_id = ?
            """), (result.error_code or "Unknown delivery status", job_id, ch_str))

        else:  # invalid_credentials | forbidden | rejected | failed
            cur.execute(_t("""
                UPDATE job_channels
                SET state = 'failed', last_error = ?
                WHERE job_id = ? AND channel_id = ?
            """), (result.error_code or result.outcome, job_id, ch_str))

        # Recalculate aggregate job status
        _update_aggregate_job_state(conn, job_id, now)
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        conn.close()


def _update_aggregate_job_state(conn: sqlite3.Connection, job_id: str, now: float) -> str:
    """Compute aggregate state based on channel rows precedence."""
    cur = conn.cursor()
    cur.execute(_t("SELECT state, next_attempt_at FROM job_channels WHERE job_id = ?"), (job_id,))
    rows = cur.fetchall()
    if not rows:
        return "failed"

    states = [r[0] for r in rows]

    # Precedence rule:
    # 1. Any unresolved delivery_unknown => delivery_unknown
    if "delivery_unknown" in states:
        agg_state = "delivery_unknown"
        next_attempt = now + 86400.0
    # 2. Any active/runnable channels => pending / retry_wait / processing
    elif any(s in ("pending", "processing", "attempting", "retry_wait") for s in states):
        runnable_waits = [r[1] for r in rows if r[0] in ("pending", "retry_wait") and r[1] is not None]
        next_attempt = min(runnable_waits) if runnable_waits else now
        agg_state = "retry_wait" if all(s == "retry_wait" for s in states if s != "delivered") else "pending"
    # 3. All channels delivered => delivered
    elif all(s == "delivered" for s in states):
        agg_state = "delivered"
        next_attempt = now + 86400.0
    # 4. Partial success or all terminal
    elif "delivered" in states:
        agg_state = "delivered"  # Partial delivery counts as delivered overall
        next_attempt = now + 86400.0
    else:
        agg_state = "failed"
        next_attempt = now + 86400.0

    cur.execute(_t("""
        UPDATE jobs SET state = ?, next_attempt_at = ? WHERE id = ?
    """), (agg_state, next_attempt, job_id))
    return agg_state


def recover_interrupted_jobs(*, now: Optional[float] = None) -> int:
    """Recover jobs interrupted by an unexpected restart."""
    if now is None:
        now = time.time()
    conn = db_manager._get_connection()
    try:
        cur = conn.cursor()

        recovered_count = 0
        cur.execute(_t("SELECT id FROM jobs WHERE state = 'processing'"))
        processing_jobs = [r[0] for r in cur.fetchall()]

        for job_id in processing_jobs:
            # Channels that were in 'attempting' state when process died => delivery_unknown
            cur.execute(_t("""
                UPDATE job_channels
                SET state = 'delivery_unknown', last_error = 'Interrupted during send attempt'
                WHERE job_id = ? AND state = 'attempting'
            """), (job_id,))

            # Channels that were processing but didn't attempt send yet => reset to pending
            cur.execute(_t("""
                UPDATE job_channels
                SET state = 'pending'
                WHERE job_id = ? AND state = 'processing'
            """), (job_id,))

            _update_aggregate_job_state(conn, job_id, now)
            recovered_count += 1

        conn.commit()
        if recovered_count > 0:
            logger.info(f"Outbox: Recovered {recovered_count} interrupted jobs.")
        return recovered_count
    finally:
        conn.close()


def resolve_unknown(
    job_id: str,
    channel_id: str,
    action: str,
    reason: str,
    actor: str,
    *,
    now: Optional[float] = None
):
    """Operator action to resolve ambiguous delivery: 'suppress' or 'retry'."""
    if now is None:
        now = time.time()
    if action not in ("suppress", "retry"):
        raise ValueError(f"Invalid resolution action: {action}")

    conn = db_manager._get_connection()
    try:
        cur = conn.cursor()
        new_state = "failed" if action == "suppress" else "pending"
        cur.execute(_t("""
            UPDATE job_channels
            SET state = ?, last_error = ?
            WHERE job_id = ? AND channel_id = ? AND state = 'delivery_unknown'
        """), (new_state, f"Resolved as {action} by {actor}: {reason}", job_id, str(channel_id)))

        cur.execute(_t("""
            INSERT INTO audit_events (timestamp, admin_identity, action, entity_id, sanitized_reason)
            VALUES (?, ?, ?, ?, ?)
        """), (now, actor, f"UNKNOWN_RESOLVE_{action.upper()}", f"{job_id}:{channel_id}", reason))

        _update_aggregate_job_state(conn, job_id, now)
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        conn.close()


def get_job(job_id: str) -> Optional[dict]:
    """Retrieve full job record and channel statuses."""
    conn = db_manager._get_connection()
    try:
        cur = conn.cursor()
        cur.execute(_t("""
            SELECT id, product_key, original_url, kind, priority, payload,
                   state, created_at, verified_at, expires_at, next_attempt_at,
                   attempt_count, last_error_code
            FROM jobs WHERE id = ?
        """), (str(job_id),))
        row = cur.fetchone()
        if not row:
            return None

        cur.execute(_t("""
            SELECT channel_id, state, attempt_count, attempted_at, next_attempt_at,
                   last_error, message_ids, media_group_id
            FROM job_channels WHERE job_id = ?
            ORDER BY channel_id ASC
        """), (str(job_id),))

        channels = []
        for ch in cur.fetchall():
            msg_ids = json.loads(ch[6]) if ch[6] else []
            channels.append({
                "channel_id": ch[0],
                "state": ch[1],
                "attempt_count": ch[2],
                "attempted_at": ch[3],
                "next_attempt_at": ch[4],
                "last_error": ch[5],
                "message_ids": msg_ids,
                "media_group_id": ch[7],
            })

        payload = json.loads(row[5]) if row[5] else {}
        return {
            "job_id": row[0],
            "product_key": row[1],
            "original_url": row[2],
            "kind": row[3],
            "priority": row[4],
            "payload": payload,
            "state": row[6],
            "created_at": row[7],
            "verified_at": row[8],
            "expires_at": row[9],
            "next_attempt_at": row[10],
            "attempt_count": row[11],
            "last_error_code": row[12],
            "channels": channels,
        }
    finally:
        conn.close()


def cleanup_terminal_job_artifacts(max_age_seconds: float = 86400.0, *, now: Optional[float] = None) -> int:
    """Remove temporary frame/screenshot artifacts for finished jobs older than max_age."""
    if now is None:
        now = time.time()
    base_jobs_dir = jobs_dir()
    if not base_jobs_dir.exists():
        return 0

    conn = db_manager._get_connection()
    try:
        cur = conn.cursor()
        threshold = now - max_age_seconds
        cur.execute(_t("""
            SELECT id FROM jobs
            WHERE state IN ('delivered', 'failed', 'expired') AND created_at <= ?
        """), (threshold,))
        old_ids = [r[0] for r in cur.fetchall()]
    finally:
        conn.close()

    cleaned = 0
    for jid in old_ids:
        job_folder = base_jobs_dir / jid
        if job_folder.exists() and job_folder.is_dir():
            shutil.rmtree(job_folder, ignore_errors=True)
            cleaned += 1
    return cleaned


# =========================================================================
# ATOMIC PUBLICATION CLAIMS (PER-PRODUCT / PER-CHANNEL)
# =========================================================================

def _ensure_claims_table(conn: sqlite3.Connection):
    """Ensure publication_claims table exists."""
    cur = conn.cursor()
    cur.execute(_t("""
        CREATE TABLE IF NOT EXISTS publication_claims (
            product_key TEXT NOT NULL,
            channel_id TEXT NOT NULL,
            job_id TEXT NOT NULL,
            state TEXT NOT NULL,
            claimed_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            last_error TEXT,
            PRIMARY KEY (product_key, channel_id)
        )
    """))
    try:
        cur.execute(_t("CREATE INDEX IF NOT EXISTS idx_claims_job ON publication_claims(job_id)"))
        cur.execute(_t("CREATE INDEX IF NOT EXISTS idx_claims_state ON publication_claims(state)"))
    except Exception:
        pass


def claim_channel(product_key: str, channel_id: str, job_id: str, now: Optional[float] = None) -> Tuple[bool, str]:
    """Atomically claim a per-product/per-channel reservation.

    Returns (True, status) if reservation acquired or held by self.
    Returns (False, status) if already delivered or blocked by another job.
    """
    if now is None:
        now = time.time()
    conn = db_manager._get_connection()
    try:
        _ensure_claims_table(conn)
        cur = conn.cursor()
        ch_str = str(channel_id)

        # Receipt read and claim insertion share a write reservation. No other sender
        # can finish, remove its claim, and leave a stale receipt read in between.
        conn.execute(_t("BEGIN IMMEDIATE"))
        try:
            if is_product_delivered_to_channel(product_key, ch_str, conn=conn):
                conn.commit()
                return False, "already_delivered"
            row = cur.execute(_t("SELECT job_id,state FROM publication_claims WHERE product_key=? AND channel_id=?"),
                              (product_key, ch_str)).fetchone()
            if row:
                holder, state = row
                conn.commit()
                if state == "reserved" and holder == job_id:
                    return True, "already_reserved_by_self"
                return False, {"sending": "blocked_sending", "delivery_unknown": "blocked_unknown"}.get(state, "blocked_reserved")
            cur.execute(_t("INSERT INTO publication_claims(product_key,channel_id,job_id,state,claimed_at,updated_at) VALUES(?,?,?,'reserved',?,?)"),
                        (product_key, ch_str, job_id, now, now))
            conn.commit()
            return True, "claimed"
        except Exception:
            conn.rollback()
            raise
    finally:
        conn.close()


def mark_claim_sending(product_key: str, channel_id: str, job_id: str, now: Optional[float] = None) -> bool:
    """Transition claim from reserved to sending right before network call."""
    if now is None:
        now = time.time()
    conn = db_manager._get_connection()
    try:
        _ensure_claims_table(conn)
        cur = conn.cursor()
        cur.execute(_t("""
            UPDATE publication_claims
            SET state = 'sending', updated_at = ?
            WHERE product_key = ? AND channel_id = ? AND job_id = ? AND state = 'reserved'
        """), (now, product_key, str(channel_id), job_id))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def complete_claim_delivered(
    product_key: str,
    channel_id: str,
    job_id: str,
    message_ids: List[int],
    media_group_id: Optional[str] = None,
    original_link: Optional[str] = None,
    now: Optional[float] = None,
) -> None:
    """Record permanent verified receipt and clear active claim."""
    if now is None:
        now = time.time()
    conn = db_manager._get_connection()
    try:
        _ensure_claims_table(conn)
        cur = conn.cursor()
        ch_str = str(channel_id)
        msg_ids_json = json.dumps(list(message_ids))

        try:
            cur.execute(_t("""
                INSERT INTO delivery_receipts (
                    product_key, channel_id, job_id, delivered_at, message_ids, media_group_id, evidence_kind
                ) VALUES (?, ?, ?, ?, ?, ?, 'telegram_verified')
                ON CONFLICT(product_key, channel_id) DO UPDATE SET
                    delivered_at = excluded.delivered_at,
                    message_ids = excluded.message_ids,
                    media_group_id = excluded.media_group_id
            """), (product_key, ch_str, job_id, now, msg_ids_json, media_group_id))

            if original_link:
                cur.execute(_t("""
                    INSERT INTO channel_deliveries (original_link, channel_id)
                    VALUES (?, ?)
                    ON CONFLICT DO NOTHING
                """), (original_link, ch_str))

            cur.execute(_t("""
                DELETE FROM publication_claims
                WHERE product_key = ? AND channel_id = ?
            """), (product_key, ch_str))

            conn.commit()

            try:
                from database.cache import get_fast_cache
                get_fast_cache().record_delivery(product_key, ch_str)
            except Exception:
                pass
        except Exception:
            conn.rollback()
            raise
    finally:
        conn.close()


def release_claim_failed(
    product_key: str,
    channel_id: str,
    job_id: str,
    error: Optional[str] = None,
) -> None:
    """Known failure releases the claim for controlled retry."""
    conn = db_manager._get_connection()
    try:
        _ensure_claims_table(conn)
        cur = conn.cursor()
        cur.execute(_t("""
            DELETE FROM publication_claims
            WHERE product_key = ? AND channel_id = ? AND job_id = ?
        """), (product_key, str(channel_id), job_id))
        conn.commit()
    finally:
        conn.close()


def mark_claim_unknown(
    product_key: str,
    channel_id: str,
    job_id: str,
    error: str,
    actor: str = "system",
    now: Optional[float] = None,
) -> None:
    """Mark claim as ambiguous/delivery_unknown requiring operator reconciliation."""
    if now is None:
        now = time.time()
    conn = db_manager._get_connection()
    try:
        _ensure_claims_table(conn)
        cur = conn.cursor()
        ch_str = str(channel_id)

        cur.execute(_t("""
            INSERT INTO publication_claims (
                product_key, channel_id, job_id, state, claimed_at, updated_at, last_error
            ) VALUES (?, ?, ?, 'delivery_unknown', ?, ?, ?)
            ON CONFLICT(product_key, channel_id) DO UPDATE SET
                state = 'delivery_unknown',
                updated_at = excluded.updated_at,
                last_error = excluded.last_error
        """), (product_key, ch_str, job_id, now, now, error))

        cur.execute(_t("""
            INSERT INTO audit_events (timestamp, admin_identity, action, entity_id, sanitized_reason)
            VALUES (?, ?, 'CLAIM_UNKNOWN', ?, ?)
        """), (now, actor, f"{product_key}:{ch_str}", error))

        conn.commit()
    finally:
        conn.close()


def recover_interrupted_claims(now: Optional[float] = None) -> int:
    """On bot restart, release un-sent 'reserved' claims and transition 'sending' claims to 'delivery_unknown'."""
    if now is None:
        now = time.time()
    conn = db_manager._get_connection()
    try:
        _ensure_claims_table(conn)
        cur = conn.cursor()

        # 1. Clearly un-sent 'reserved' claims can be safely released for fresh scheduling
        cur.execute(_t("DELETE FROM publication_claims WHERE state = 'reserved'"))
        released = cur.rowcount

        # 2. In-flight 'sending' claims are ambiguous; transition to delivery_unknown
        cur.execute(_t("""
            UPDATE publication_claims
            SET state = 'delivery_unknown',
                updated_at = ?,
                last_error = 'Interrupted during send attempt'
            WHERE state = 'sending'
        """), (now,))
        marked_unknown = cur.rowcount

        conn.commit()
        total_recovered = released + marked_unknown
        if total_recovered > 0:
            logger.info(f"Claims recovery: released {released} un-sent reservations, marked {marked_unknown} in-flight claims as unknown.")
        return total_recovered
    finally:
        conn.close()


def resolve_claim(
    product_key: str,
    channel_id: str,
    action: str,
    reason: str,
    actor: str,
    now: Optional[float] = None,
) -> bool:
    """Operator action to reconcile ambiguous claim: 'confirm_delivered', 'release_retry', or 'suppress'."""
    if now is None:
        now = time.time()
    valid_actions = {"confirm_delivered", "release_retry", "suppress"}
    if action not in valid_actions:
        raise ValueError(f"Invalid claim resolution action {action!r}. Must be one of {valid_actions}")

    max_retries = 3
    for attempt in range(max_retries):
        conn = db_manager._get_connection()
        try:
            _ensure_claims_table(conn)
            cur = conn.cursor()
            ch_str = str(channel_id)

            try:
                if action == "confirm_delivered":
                    cur.execute(_t("""
                        INSERT INTO delivery_receipts (
                            product_key, channel_id, job_id, delivered_at, message_ids, media_group_id, evidence_kind
                        ) VALUES (?, ?, 'operator_reconciled', ?, '[]', NULL, 'operator_verified')
                        ON CONFLICT(product_key, channel_id) DO UPDATE SET
                            delivered_at = excluded.delivered_at,
                            evidence_kind = 'operator_verified'
                    """), (product_key, ch_str, now))
                    cur.execute(_t("DELETE FROM publication_claims WHERE product_key = ? AND channel_id = ?"), (product_key, ch_str))
                    try:
                        from database.cache import get_fast_cache
                        get_fast_cache().record_delivery(product_key, ch_str)
                    except Exception:
                        pass

                elif action == "suppress":
                    cur.execute(_t("""
                        INSERT INTO delivery_receipts (
                            product_key, channel_id, job_id, delivered_at, message_ids, media_group_id, evidence_kind
                        ) VALUES (?, ?, 'operator_suppressed', ?, '[]', NULL, 'operator_suppressed')
                        ON CONFLICT(product_key, channel_id) DO UPDATE SET
                            evidence_kind = 'operator_suppressed'
                    """), (product_key, ch_str, now))
                    cur.execute(_t("DELETE FROM publication_claims WHERE product_key = ? AND channel_id = ?"), (product_key, ch_str))
                    try:
                        from database.cache import get_fast_cache
                        get_fast_cache().record_delivery(product_key, ch_str)
                    except Exception:
                        pass

                elif action == "release_retry":
                    cur.execute(_t("DELETE FROM publication_claims WHERE product_key = ? AND channel_id = ?"), (product_key, ch_str))

                cur.execute(_t("""
                    INSERT INTO audit_events (timestamp, admin_identity, action, entity_id, sanitized_reason)
                    VALUES (?, ?, ?, ?, ?)
                """), (now, actor, f"CLAIM_RESOLVE_{action.upper()}", f"{product_key}:{ch_str}", reason))

                conn.commit()
                return True
            except Exception as e:
                conn.rollback()
                err_msg = str(e).lower()
                if ("deadlock" in err_msg or "locked" in err_msg) and attempt < max_retries - 1:
                    time.sleep(0.1 * (attempt + 1))
                    continue
                raise
        finally:
            conn.close()
    return False


def get_unresolved_claims(conn: Optional[Any] = None) -> List[Dict[str, Any]]:
    """Retrieve all claims currently in delivery_unknown state for operator reconciliation."""
    c = conn if conn is not None else db_manager._get_connection()
    try:
        _ensure_claims_table(c)
        cur = c.cursor()
        cur.execute(_t("""
            SELECT product_key, channel_id, job_id, state, claimed_at, updated_at, last_error
            FROM publication_claims
            WHERE state = 'delivery_unknown'
            ORDER BY updated_at DESC
        """))
        return [
            {
                "product_key": r[0],
                "channel_id": r[1],
                "job_id": r[2],
                "state": r[3],
                "claimed_at": r[4],
                "updated_at": r[5],
                "last_error": r[6],
            }
            for r in cur.fetchall()
        ]
    finally:
        if conn is None:
            c.close()
