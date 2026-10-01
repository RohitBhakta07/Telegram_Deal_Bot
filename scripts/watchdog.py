"""
scripts/watchdog.py — Host watchdog monitoring application liveness.

Policy:
- Probes /health/live (Liveness only, NOT readiness).
- After 3 consecutive failed minute-spaced probes, triggers restart.
- Capped at maximum 3 restarts per hour.
- Provider outages affect readiness only, avoiding endless restart loops.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
import urllib.error
import urllib.request

logger = logging.getLogger("watchdog")


class WatchdogMonitor:
    def __init__(
        self,
        probe_url: str = "http://127.0.0.1:8000/health/live",
        consecutive_failure_threshold: int = 3,
        max_restarts_per_hour: int = 3,
    ) -> None:
        self.probe_url = probe_url
        self.consecutive_failure_threshold = consecutive_failure_threshold
        self.max_restarts_per_hour = max_restarts_per_hour
        self.consecutive_failures = 0
        self.restart_timestamps: list[float] = []

    def probe(self, timeout: float = 5.0) -> bool:
        """Probe liveness endpoint. Returns True if HTTP 200, False otherwise."""
        try:
            req = urllib.request.Request(
                self.probe_url,
                headers={"User-Agent": "DealHunterWatchdog/1.0"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return response.status == 200
        except Exception:
            return False

    def record_probe_result(self, success: bool, now: float | None = None) -> tuple[bool, str]:
        """
        Record a probe result.
        Returns (should_restart: bool, reason: str).
        """
        curr_time = time.time() if now is None else now
        if success:
            if self.consecutive_failures > 0:
                logger.info(f"Liveness probe recovered after {self.consecutive_failures} failures.")
            self.consecutive_failures = 0
            return False, "healthy"

        self.consecutive_failures += 1
        logger.warning(
            f"Liveness probe failed ({self.consecutive_failures}/{self.consecutive_failure_threshold})"
        )

        if self.consecutive_failures >= self.consecutive_failure_threshold:
            # Check restart cap in the last 3600 seconds
            one_hour_ago = curr_time - 3600.0
            self.restart_timestamps = [t for t in self.restart_timestamps if t > one_hour_ago]

            if len(self.restart_timestamps) >= self.max_restarts_per_hour:
                msg = (
                    f"Restart cap reached ({len(self.restart_timestamps)} restarts in last hour). "
                    "Refusing automatic restart to prevent crash loop. Alerting operator."
                )
                logger.critical(msg)
                return False, msg

            return True, f"{self.consecutive_failures} consecutive liveness failures."

        return False, f"failure_count_{self.consecutive_failures}"

    def execute_restart(self, now: float | None = None) -> bool:
        """Record restart timestamp and return True if restart proceeded."""
        curr_time = time.time() if now is None else now
        self.restart_timestamps.append(curr_time)
        self.consecutive_failures = 0
        logger.info(f"Executing restart (restarts in last hour: {len(self.restart_timestamps)})")
        return True


def run_watchdog_loop(
    probe_url: str = "http://127.0.0.1:8000/health/live",
    interval_seconds: float = 60.0,
    stop_event=None,
):
    monitor = WatchdogMonitor(probe_url=probe_url)
    logger.info(f"Starting watchdog loop on {probe_url} every {interval_seconds}s")

    while stop_event is None or not stop_event.is_set():
        success = monitor.probe()
        should_restart, reason = monitor.record_probe_result(success)

        if should_restart:
            logger.error(f"WATCHDOG RESTART TRIGGERED: {reason}")
            monitor.execute_restart()
            # On Linux host, systemd or docker restart would be invoked here:
            # os.system("systemctl restart deal-hunter")
            time.sleep(10.0)

        if stop_event:
            if stop_event.wait(timeout=interval_seconds):
                break
        else:
            time.sleep(interval_seconds)


def main():
    parser = argparse.ArgumentParser(description="Deal Hunter Watchdog Monitor")
    parser.add_argument("--url", default="http://127.0.0.1:8000/health/live")
    parser.add_argument("--interval", type=float, default=60.0)
    parser.add_argument("--check-once", action="store_true")
    args = parser.parse_args()

    monitor = WatchdogMonitor(probe_url=args.url)
    if args.check_once:
        ok = monitor.probe()
        print(f"Liveness probe: {'OK (200)' if ok else 'FAIL'}")
        sys.exit(0 if ok else 1)

    run_watchdog_loop(probe_url=args.url, interval_seconds=args.interval)


if __name__ == "__main__":
    main()
