"""P23 dry-run notification and DLQ proof."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from app.observability.incident_store import AlertRecord


REAL_NOTIFICATION_ALLOWED = False


class NotificationAttemptState(StrEnum):
    DRY_RUN = "dry_run"
    RETRY = "retry"
    DLQ = "dlq"


@dataclass(frozen=True)
class NotificationAttempt:
    attempt_id: str
    alert_id: str
    route_id: str
    state: NotificationAttemptState
    created_at: datetime
    reason: str
    sent: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "attempt_id": self.attempt_id,
            "alert_id": self.alert_id,
            "route_id": self.route_id,
            "state": self.state.value,
            "created_at": (self.created_at if self.created_at.tzinfo else self.created_at.replace(tzinfo=UTC)).isoformat(),
            "reason": self.reason,
            "sent": self.sent,
            "content_included": False,
        }


@dataclass(frozen=True)
class NotificationDlqEntry:
    attempt: NotificationAttempt
    owner: str
    retry_after_seconds: int
    self_loop_guard: bool = True

    def public(self) -> dict[str, Any]:
        return {
            "attempt": self.attempt.public(),
            "owner": self.owner,
            "retry_after_seconds": self.retry_after_seconds,
            "self_loop_guard": self.self_loop_guard,
        }


class DryRunNotificationWorker:
    """Notification worker proof that never sends real notifications."""

    def __init__(self) -> None:
        self.attempts: list[NotificationAttempt] = []
        self.dlq: list[NotificationDlqEntry] = []
        self._attempts_by_dedup_key: dict[tuple[str, str], NotificationAttempt] = {}

    def dispatch(self, alert: AlertRecord, *, route_id: str, owner: str, simulate_failure: bool = False) -> NotificationAttempt:
        if REAL_NOTIFICATION_ALLOWED:
            raise RuntimeError("real_notification_must_not_be_enabled_in_p23_r0")
        dedup_key = (alert.dedup_grouping_key, route_id)
        existing = self._attempts_by_dedup_key.get(dedup_key)
        if existing is not None and existing.state != NotificationAttemptState.DLQ:
            # Idempotent dedup: a repeated dispatch for the same
            # dedup_grouping_key/route must not create a duplicate attempt.
            return existing
        if simulate_failure:
            state = NotificationAttemptState.DLQ
            reason = "notification_failure_entered_dlq"
        elif existing is not None and existing.state == NotificationAttemptState.DLQ:
            # Minimal retry path: re-dispatch after a DLQ'd attempt is a retry.
            state = NotificationAttemptState.RETRY
            reason = "retry_after_dlq"
        else:
            state = NotificationAttemptState.DRY_RUN
            reason = "dry-run/no_telemetry"
        attempt = NotificationAttempt(
            attempt_id=f"attempt-{len(self.attempts) + 1}",
            alert_id=alert.alert_id,
            route_id=route_id,
            state=state,
            created_at=datetime.now(UTC),
            reason=reason,
            sent=False,
        )
        self.attempts.append(attempt)
        self._attempts_by_dedup_key[dedup_key] = attempt
        if simulate_failure:
            self.dlq.append(NotificationDlqEntry(attempt=attempt, owner=owner, retry_after_seconds=60))
        return attempt


assert REAL_NOTIFICATION_ALLOWED is False
