"""Time and timezone utilities for Deal Hunter Bot.

Ensures all displayed times, logs, and boundary queries are correctly formatted
in Asia/Kolkata (IST), while all internal storage and timestamps remain standard
UTC epoch seconds.
"""

from datetime import datetime, time as dtime, timezone, timedelta
from typing import Optional, Tuple

try:
    from zoneinfo import ZoneInfo
    IST = ZoneInfo("Asia/Kolkata")
except Exception:
    IST = timezone(timedelta(hours=5, minutes=30), name="Asia/Kolkata")

UTC = timezone.utc


def now_utc_epoch() -> float:
    """Return current UTC epoch timestamp in seconds."""
    return datetime.now(UTC).timestamp()


def now_ist() -> datetime:
    """Return current datetime object in Asia/Kolkata timezone."""
    return datetime.now(IST)


def epoch_to_ist(epoch: Optional[float] = None) -> datetime:
    """Convert UTC epoch seconds (or current time) to Asia/Kolkata datetime."""
    if epoch is None:
        return now_ist()
    return datetime.fromtimestamp(epoch, tz=UTC).astimezone(IST)


def format_ist_time(
    epoch: Optional[float] = None,
    fmt: str = "%d %b %Y, %I:%M %p IST",
) -> str:
    """Format an epoch timestamp in Asia/Kolkata (IST) time string."""
    dt = epoch_to_ist(epoch)
    return dt.strftime(fmt)


def ist_today_utc_bounds(ref_time: Optional[float] = None) -> Tuple[float, float]:
    """Calculate the UTC epoch start and end timestamps corresponding to 'today' in IST.

    Starts at 00:00:00.000000 IST and ends at 23:59:59.999999 IST.
    Prevents UTC midnight query bugs on Indian deals.
    """
    dt_ist = epoch_to_ist(ref_time)
    start_of_day_ist = datetime.combine(dt_ist.date(), dtime.min, tzinfo=IST)
    end_of_day_ist = datetime.combine(dt_ist.date(), dtime.max, tzinfo=IST)
    return (
        start_of_day_ist.astimezone(UTC).timestamp(),
        end_of_day_ist.astimezone(UTC).timestamp(),
    )


def is_evidence_fresh(
    verified_at: Optional[float],
    max_age_seconds: float,
    *,
    now: Optional[float] = None,
) -> bool:
    """Return True if verified observation timestamp is within max_age_seconds."""
    if verified_at is None:
        return False
    curr = now_utc_epoch() if now is None else now
    age = curr - verified_at
    return 0.0 <= age <= max_age_seconds
