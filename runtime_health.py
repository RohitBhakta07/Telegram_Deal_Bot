"""
runtime_health.py — Production health, liveness, readiness, and diagnostics tracking.

Defines:
- Liveness (/health/live): 200 when worker/process is responsive, 503 when progress is stale > 120s
  outside a declared bounded operation. Missing configuration is NOT a crash loop.
- Readiness (/health/ready): 200 when database and gates permit safe operation.
  Returns 200 {"status": "paused"} when paused by operator.
  Returns 503 for startup, missing master key, broken DB, or provider failure.
- Diagnostics: Authenticated detailed telemetry without leaking credentials.
"""
from __future__ import annotations

import logging
import os
import shutil
import threading
import time
from typing import Any

from database import db_manager
import runtime_env
import secret_store

logger = logging.getLogger("dealbuddy")

MAX_STALENESS_SECONDS: float = 120.0


class HealthTracker:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._start_time = time.time()
        self._last_progress_monotonic = time.monotonic()
        self._last_progress_epoch = time.time()
        self._current_phase = "starting"
        self._declared_deadline_monotonic: float | None = None
        self._expected_wake_time_monotonic: float | None = None
        self._expected_wake_time_epoch: float | None = None
        self._details: dict[str, Any] = {}
        self._worker_thread: threading.Thread | None = None
        self._recent_errors: list[dict[str, Any]] = []

    def reset(self) -> None:
        with self._lock:
            self._start_time = time.time()
            self._last_progress_monotonic = time.monotonic()
            self._last_progress_epoch = time.time()
            self._current_phase = "starting"
            self._declared_deadline_monotonic = None
            self._expected_wake_time_monotonic = None
            self._expected_wake_time_epoch = None
            self._details = {}
            self._worker_thread = None
            self._recent_errors.clear()

    def set_worker_thread(self, thread: threading.Thread | None) -> None:
        with self._lock:
            self._worker_thread = thread

    def record_progress(
        self,
        phase: str,
        *,
        deadline: float | None = None,
        wake_time: float | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """
        Record worker progress.
        - phase: current execution phase ('idle', 'scraping', 'processing', 'sleeping', 'paused', etc.)
        - deadline: monotonic timestamp for a bounded long-running operation (e.g. browser scraping)
        - wake_time: monotonic timestamp for when a deliberate sleep is scheduled to end
        - details: sanitized context details
        """
        with self._lock:
            now_mono = time.monotonic()
            now_epoch = time.time()
            self._current_phase = phase
            self._last_progress_monotonic = now_mono
            self._last_progress_epoch = now_epoch
            self._declared_deadline_monotonic = deadline
            self._expected_wake_time_monotonic = wake_time
            if wake_time is not None:
                sleep_delta = max(0.0, wake_time - now_mono)
                self._expected_wake_time_epoch = now_epoch + sleep_delta
            else:
                self._expected_wake_time_epoch = None
            if details:
                self._details = dict(details)

    def record_error(self, code: str, message: str) -> None:
        with self._lock:
            self._recent_errors.append({
                "time": time.time(),
                "code": code,
                "message": message[:200],
            })
            if len(self._recent_errors) > 20:
                self._recent_errors.pop(0)

    def check_liveness(self, now: float | None = None) -> tuple[bool, dict[str, Any]]:
        """
        Check process/worker liveness.
        Returns (is_live: bool, data: dict).
        - 200 (True): Worker is actively progressing, deliberately sleeping, or within declared deadline.
        - 503 (False): Worker thread dead or progress stale beyond 120s outside declared operation.
        """
        with self._lock:
            current_mono = time.monotonic() if now is None else now

            # If a worker thread is registered and has terminated:
            if self._worker_thread is not None and not self._worker_thread.is_alive():
                return False, {
                    "status": "dead",
                    "reason": "worker_thread_terminated",
                    "phase": self._current_phase,
                    "last_progress": self._last_progress_epoch,
                }

            # If in terminal shutdown:
            if self._current_phase in ("shutting_down", "stopped"):
                return False, {
                    "status": "terminating",
                    "phase": self._current_phase,
                }

            # 1. Check if within declared bounded operation deadline:
            if self._declared_deadline_monotonic is not None:
                if current_mono <= self._declared_deadline_monotonic:
                    return True, {
                        "status": "live",
                        "phase": self._current_phase,
                        "within_deadline": True,
                        "deadline_remaining_sec": round(self._declared_deadline_monotonic - current_mono, 1),
                    }

            # 2. Check if deliberately sleeping:
            if self._expected_wake_time_monotonic is not None:
                if current_mono <= self._expected_wake_time_monotonic:
                    return True, {
                        "status": "live",
                        "phase": self._current_phase,
                        "sleeping_until_epoch": self._expected_wake_time_epoch,
                        "sleep_remaining_sec": round(self._expected_wake_time_monotonic - current_mono, 1),
                    }

            # 3. Check staleness threshold:
            staleness = current_mono - self._last_progress_monotonic
            if staleness <= MAX_STALENESS_SECONDS:
                return True, {
                    "status": "live",
                    "phase": self._current_phase,
                    "staleness_sec": round(staleness, 1),
                }

            # Stale progress beyond 120 seconds outside declared operation
            return False, {
                "status": "stale",
                "reason": "progress_stale_beyond_threshold",
                "staleness_sec": round(staleness, 1),
                "threshold_sec": MAX_STALENESS_SECONDS,
                "phase": self._current_phase,
            }

    def check_readiness(self) -> tuple[int, dict[str, Any]]:
        """
        Check system readiness to execute and publish deals.
        Returns (http_status_code: int, data: dict).
        - 200: System is fully ready, OR operator paused ("status": "paused").
        - 503: Database error, outdated schema, missing encryption keys, or blocked provider.
        """
        # 1. Master key check
        if not secret_store.has_master_key():
            return 503, {
                "status": "not_ready",
                "reason": "master_key_missing",
                "message": "Encryption master key is not configured or inaccessible.",
            }

        # 2. Database connectivity
        try:
            bot_status = db_manager.get_setting("bot_status", "ON")
        except Exception as exc:
            return 503, {
                "status": "not_ready",
                "reason": "database_error",
                "message": f"Database unreachable: {type(exc).__name__}",
            }

        # 3. Schema version verification
        try:
            from database.migrations import get_schema_version
            version = get_schema_version()
            if version < 2:
                return 503, {
                    "status": "not_ready",
                    "reason": "migration_required",
                    "message": f"Database schema version {version} is behind required version 2.",
                }
        except Exception as exc:
            return 503, {
                "status": "not_ready",
                "reason": "migration_check_error",
                "message": str(exc),
            }

        from credential_recovery import key_status
        if key_status()['state'] != 'ready':
            return 503, {"status": "not_ready", "reason": "master_key_unavailable",
                         "message": "Credential recovery required; see authenticated settings."}

        # 4. Operator intentional pause (healthy state when configured)
        if str(bot_status).strip().upper() == "OFF":
            return 200, {
                "status": "paused",
                "message": "Bot publishing is intentionally paused by operator.",
                "bot_status": "OFF",
            }

        # 5. Required credentials presence and sanity
        try:
            bot_token = secret_store.get_secret("BOT_TOKEN")
            if not bot_token:
                return 503, {
                    "status": "not_ready",
                    "reason": "credentials_not_configured",
                    "message": "Telegram BOT_TOKEN is not configured in database.",
                }
        except Exception as exc:
            return 503, {
                "status": "not_ready",
                "reason": "credentials_error",
                "message": f"Cannot read credentials: {type(exc).__name__}",
            }

        # 6. Check credential checks table for recorded fatal errors (e.g. 401 Unauthorized)
        try:
            from credential_validation import get_credential_status
            token_check = get_credential_status("BOT_TOKEN")
            if token_check and token_check.get("state") == "invalid":
                return 503, {
                    "status": "not_ready",
                    "reason": "invalid_credentials",
                    "message": "Telegram BOT_TOKEN was validated and rejected by provider (HTTP 401).",
                    "code": token_check.get("sanitized_code"),
                }
        except Exception:
            pass

        return 200, {
            "status": "ready",
            "phase": self._current_phase,
            "bot_status": "ON",
            "timestamp": time.time(),
        }

    def get_diagnostics(self) -> dict[str, Any]:
        """
        Return comprehensive sanitized telemetry for authenticated dashboard/monitoring.
        Never contains credentials or secret values.
        """
        with self._lock:
            now_mono = time.monotonic()
            uptime_sec = round(time.time() - self._start_time, 1)
            staleness = round(now_mono - self._last_progress_monotonic, 1)

            data_dir = runtime_env.get_data_dir()
            disk_free_mb = 0.0
            try:
                usage = shutil.disk_usage(data_dir)
                disk_free_mb = round(usage.free / (1024 * 1024), 1)
            except Exception:
                pass

            # Outbox stats
            outbox_stats: dict[str, int] = {}
            try:
                from database.migrations import get_connection
                with get_connection() as conn:
                    rows = conn.execute(
                        "SELECT state, count(*) FROM jobs GROUP BY state"
                    ).fetchall()
                    outbox_stats = {r[0]: r[1] for r in rows}
            except Exception:
                pass

            # Channel counts
            channels_count = 0
            try:
                channels_count = len(db_manager.get_all_channels())
            except Exception:
                pass

            return {
                "uptime_seconds": uptime_sec,
                "current_phase": self._current_phase,
                "last_progress_epoch": self._last_progress_epoch,
                "staleness_seconds": staleness,
                "declared_deadline_remaining": (
                    round(self._declared_deadline_monotonic - now_mono, 1)
                    if self._declared_deadline_monotonic and self._declared_deadline_monotonic > now_mono
                    else None
                ),
                "expected_wake_epoch": self._expected_wake_time_epoch,
                "details": dict(self._details),
                "disk_free_mb": disk_free_mb,
                "data_dir": data_dir,
                "channels_count": channels_count,
                "outbox_jobs": outbox_stats,
                "master_key_configured": secret_store.has_master_key(),
                "bot_token_configured": bool(secret_store.get_secret("BOT_TOKEN")),
                "extrape_configured": bool(secret_store.get_secret("EXTRAPE_AFFID")),
                "recent_errors": list(self._recent_errors),
            }


# Global singleton instance
health_tracker = HealthTracker()
