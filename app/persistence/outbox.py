"""P12 transactional outbox contract proof with lease/fencing semantics."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Mapping


class OutboxStatus(StrEnum):
    PENDING = "pending"
    LEASED = "leased"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DLQ = "dlq"


class OutboxLeaseError(RuntimeError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status_code = 409


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class OutboxMessage:
    message_id: str
    operation_id: str
    event_type: str
    dispatch_envelope: Mapping[str, Any]
    status: OutboxStatus
    version: int
    fencing_token: str
    created_at: str
    updated_at: str
    lease_owner: str | None = None
    lease_until: str | None = None
    attempts: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "status", OutboxStatus(self.status))
        if not self.message_id or not self.operation_id or not self.fencing_token:
            raise OutboxLeaseError("OUTBOX_IDENTITY_REQUIRED", "message_id, operation_id and fencing_token are required")

    def public(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "operation_id": self.operation_id,
            "event_type": self.event_type,
            "status": self.status.value,
            "version": self.version,
            "lease_owner": self.lease_owner,
            "lease_until": self.lease_until,
            "attempts": self.attempts,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class InMemoryOutbox:
    def __init__(self) -> None:
        self._messages: dict[str, OutboxMessage] = {}

    def enqueue(self, *, operation_id: str, event_type: str, dispatch_envelope: Mapping[str, Any]) -> OutboxMessage:
        now = _now().isoformat()
        message = OutboxMessage(
            message_id=f"outbox-{uuid.uuid4()}",
            operation_id=operation_id,
            event_type=event_type,
            dispatch_envelope=dict(dispatch_envelope),
            status=OutboxStatus.PENDING,
            version=1,
            fencing_token=f"outbox-fence-{uuid.uuid4()}",
            created_at=now,
            updated_at=now,
        )
        self._messages[message.message_id] = message
        return message

    def lease(self, *, owner: str, ttl: timedelta = timedelta(seconds=30), now: datetime | None = None) -> OutboxMessage | None:
        now = now or _now()
        for message in self._messages.values():
            lease_until = datetime.fromisoformat(message.lease_until) if message.lease_until else None
            lease_expired = lease_until is not None and lease_until <= now
            if message.status == OutboxStatus.PENDING or (message.status == OutboxStatus.LEASED and lease_expired):
                leased = replace(
                    message,
                    status=OutboxStatus.LEASED,
                    version=message.version + 1,
                    lease_owner=owner,
                    lease_until=(now + ttl).isoformat(),
                    attempts=message.attempts + 1,
                    updated_at=now.isoformat(),
                )
                self._messages[message.message_id] = leased
                return leased
        return None

    def mark_succeeded(self, message_id: str, *, fencing_token: str) -> OutboxMessage:
        message = self._messages[message_id]
        if message.fencing_token != fencing_token:
            raise OutboxLeaseError("OUTBOX_FENCING_MISMATCH", "outbox fencing token mismatch")
        updated = replace(message, status=OutboxStatus.SUCCEEDED, version=message.version + 1, updated_at=_now().isoformat())
        self._messages[message_id] = updated
        return updated

    def mark_failed(self, message_id: str, *, fencing_token: str, dlq: bool = False) -> OutboxMessage:
        message = self._messages[message_id]
        if message.fencing_token != fencing_token:
            raise OutboxLeaseError("OUTBOX_FENCING_MISMATCH", "outbox fencing token mismatch")
        updated = replace(
            message,
            status=OutboxStatus.DLQ if dlq else OutboxStatus.FAILED,
            version=message.version + 1,
            updated_at=_now().isoformat(),
        )
        self._messages[message_id] = updated
        return updated

    def get(self, message_id: str) -> OutboxMessage | None:
        return self._messages.get(message_id)
