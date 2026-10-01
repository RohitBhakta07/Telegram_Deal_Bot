"""Structured result object for Telegram publishing outcomes."""

from dataclasses import dataclass
from typing import Tuple, Optional


@dataclass(frozen=True)
class SendResult:
    """Classified outcome of a Telegram publishing attempt."""
    outcome: str  # delivered | retryable | invalid_credentials | forbidden | rejected | unknown
    message_ids: Tuple[int, ...] = ()
    media_group_id: Optional[str] = None
    retry_after: Optional[int] = None
    error_code: Optional[str] = None

    @property
    def is_success(self) -> bool:
        return self.outcome == "delivered" and len(self.message_ids) == 2 and bool(self.media_group_id)
