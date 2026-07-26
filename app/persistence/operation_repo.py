"""P12 in-memory Operation/idempotency repository contract proof."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Mapping

from app.gateway.resource_scope import ResourceScope
from app.persistence.operation_state import OperationRecord, OperationState


P12_REQUEST_HASH_VERSION = "p12.request-hash.v1"


class IdempotencyConflict(RuntimeError):
    def __init__(self, detail: str = "idempotency key was reused with a different request hash"):
        super().__init__(detail)
        self.code = "IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_HASH"
        self.status_code = 409
        self.detail = detail


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class OperationRequest:
    subject_id: str
    credential_or_capability_version: str
    action_code: str
    resource_scope: ResourceScope
    resource_type: str
    resource_id: str
    body_digest: str
    query_digest: str
    if_match: str | None
    idempotency_key: str
    request_id: str | None = None
    trace_id: str | None = None
    public_summary: Mapping[str, Any] | None = None
    contract_version: str = P12_REQUEST_HASH_VERSION

    def __post_init__(self) -> None:
        missing = [
            name
            for name in (
                "subject_id",
                "credential_or_capability_version",
                "action_code",
                "resource_type",
                "resource_id",
                "body_digest",
                "query_digest",
                "idempotency_key",
            )
            if not getattr(self, name)
        ]
        if missing:
            raise ValueError(f"operation request missing fields: {', '.join(missing)}")


def canonical_request_hash(request: OperationRequest) -> str:
    return _digest(
        {
            "version": request.contract_version,
            "subject_id": request.subject_id,
            "credential_or_capability_version": request.credential_or_capability_version,
            "action_code": request.action_code,
            "resource_type": request.resource_type,
            "resource_id": request.resource_id,
            "resource_scope": request.resource_scope.normalized(),
            "body_digest": request.body_digest,
            "query_digest": request.query_digest,
            "if_match": request.if_match,
            "idempotency_key": request.idempotency_key,
        }
    )


@dataclass(frozen=True, slots=True)
class OperationReplay:
    status_code: int
    replay_kind: str
    operation: OperationRecord
    location: str
    retry_after: int | None = None

    def public(self) -> dict[str, Any]:
        payload = {
            "status_code": self.status_code,
            "replay_kind": self.replay_kind,
            "operation": self.operation.public(),
            "location": self.location,
        }
        if self.retry_after is not None:
            payload["retry_after"] = self.retry_after
        return payload


def replay_for_operation(record: OperationRecord) -> OperationReplay:
    location = f"/v2/operations/{record.operation_id}"
    if record.state in {OperationState.QUEUED, OperationState.RUNNING}:
        return OperationReplay(409, "in_flight", record, location, retry_after=5)
    if record.state in {OperationState.REQUESTED, OperationState.PENDING_APPROVAL, OperationState.APPROVED}:
        return OperationReplay(202, "pending", record, location, retry_after=5)
    if record.state == OperationState.FAILED and dict(record.public_summary).get("unknown_outcome"):
        return OperationReplay(503, "reconciliation_required", record, location, retry_after=30)
    return OperationReplay(200, "terminal", record, location)


class InMemoryOperationRepository:
    def __init__(self) -> None:
        self._by_id: dict[str, OperationRecord] = {}
        self._by_key: dict[tuple[str, str, str, str, str], str] = {}

    def create_or_replay(self, request: OperationRequest) -> tuple[OperationRecord, OperationReplay | None]:
        request_hash = canonical_request_hash(request)
        scope = request.resource_scope.normalized()
        key = (
            str(scope.get("tenant_id") or ""),
            str(scope.get("project_id") or ""),
            request.action_code,
            request.resource_id,
            request.idempotency_key,
        )
        existing_id = self._by_key.get(key)
        if existing_id:
            existing = self._by_id[existing_id]
            if existing.request_hash != request_hash:
                raise IdempotencyConflict()
            return existing, replay_for_operation(existing)
        now = _now()
        operation_id = f"op-{uuid.uuid4()}"
        record = OperationRecord(
            operation_id=operation_id,
            state=OperationState.REQUESTED,
            version=1,
            fencing_token=f"fence-{uuid.uuid4()}",
            tenant_id=str(scope.get("tenant_id") or ""),
            project_id=scope.get("project_id"),
            action_code=request.action_code,
            resource_type=request.resource_type,
            resource_id=request.resource_id,
            resource_scope=scope,
            idempotency_key=request.idempotency_key,
            request_hash=request_hash,
            public_summary=request.public_summary or {"content_included": False},
            created_at=now,
            updated_at=now,
            request_id=request.request_id,
            trace_id=request.trace_id,
        )
        self._by_id[operation_id] = record
        self._by_key[key] = operation_id
        return record, None

    def get(self, operation_id: str) -> OperationRecord | None:
        return self._by_id.get(operation_id)

    def save(self, record: OperationRecord) -> OperationRecord:
        if record.operation_id not in self._by_id:
            raise KeyError(record.operation_id)
        self._by_id[record.operation_id] = record
        return record

    def mark_unknown_outcome(self, record: OperationRecord, *, reason: str = "unknown_outcome") -> OperationRecord:
        updated = replace(
            record,
            state=OperationState.FAILED,
            version=record.version + 1,
            public_summary={**dict(record.public_summary), "unknown_outcome": True, "reason": reason},
            updated_at=_now(),
        )
        return self.save(updated)
