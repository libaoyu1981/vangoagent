"""P12 Operation state machine with version and fencing checks."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Mapping


P12_OPERATION_CONTRACT_VERSION = "p12.operation.v1"


class OperationState(StrEnum):
    REQUESTED = "requested"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CONTROL_ROLLED_BACK = "control_rolled_back"
    COMPENSATION_PENDING = "compensation_pending"
    COMPENSATED = "compensated"
    MANUAL_ACTION_REQUIRED = "manual_action_required"
    EXPIRED = "expired"


TERMINAL_STATES = frozenset(
    {
        OperationState.SUCCEEDED,
        OperationState.COMPENSATED,
        OperationState.MANUAL_ACTION_REQUIRED,
        OperationState.EXPIRED,
    }
)


ALLOWED_TRANSITIONS: dict[OperationState, frozenset[OperationState]] = {
    OperationState.REQUESTED: frozenset(
        {
            OperationState.PENDING_APPROVAL,
            OperationState.APPROVED,
            OperationState.QUEUED,
            OperationState.FAILED,
            OperationState.EXPIRED,
        }
    ),
    OperationState.PENDING_APPROVAL: frozenset(
        {OperationState.APPROVED, OperationState.FAILED, OperationState.EXPIRED}
    ),
    OperationState.APPROVED: frozenset({OperationState.QUEUED, OperationState.FAILED, OperationState.EXPIRED}),
    OperationState.QUEUED: frozenset({OperationState.RUNNING, OperationState.FAILED, OperationState.EXPIRED}),
    OperationState.RUNNING: frozenset(
        {
            OperationState.SUCCEEDED,
            OperationState.FAILED,
            OperationState.COMPENSATION_PENDING,
            OperationState.MANUAL_ACTION_REQUIRED,
        }
    ),
    OperationState.SUCCEEDED: frozenset({OperationState.CONTROL_ROLLED_BACK, OperationState.COMPENSATION_PENDING}),
    OperationState.FAILED: frozenset(
        {OperationState.COMPENSATION_PENDING, OperationState.MANUAL_ACTION_REQUIRED, OperationState.EXPIRED}
    ),
    OperationState.CONTROL_ROLLED_BACK: frozenset(
        {OperationState.COMPENSATION_PENDING, OperationState.COMPENSATED, OperationState.MANUAL_ACTION_REQUIRED}
    ),
    OperationState.COMPENSATION_PENDING: frozenset(
        {OperationState.COMPENSATED, OperationState.MANUAL_ACTION_REQUIRED, OperationState.FAILED}
    ),
    OperationState.COMPENSATED: frozenset(),
    OperationState.MANUAL_ACTION_REQUIRED: frozenset(),
    OperationState.EXPIRED: frozenset(),
}


class OperationTransitionError(RuntimeError):
    def __init__(self, code: str, detail: str, *, status_code: int = 409):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status_code = status_code


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class OperationRecord:
    operation_id: str
    state: OperationState
    version: int
    fencing_token: str
    tenant_id: str
    project_id: str | None
    action_code: str
    resource_type: str
    resource_id: str
    resource_scope: Mapping[str, Any]
    idempotency_key: str
    request_hash: str
    public_summary: Mapping[str, Any]
    created_at: str
    updated_at: str
    request_id: str | None = None
    trace_id: str | None = None
    reason: str | None = None
    contract_version: str = P12_OPERATION_CONTRACT_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "state", OperationState(self.state))
        if self.version < 1:
            raise OperationTransitionError("OPERATION_VERSION_INVALID", "operation version must be positive")
        if not self.fencing_token:
            raise OperationTransitionError("OPERATION_FENCING_TOKEN_REQUIRED", "fencing_token is required")
        if not self.operation_id or not self.tenant_id or not self.action_code:
            raise OperationTransitionError("OPERATION_IDENTITY_REQUIRED", "operation identity fields are required")

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    def public(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "state": self.state.value,
            "version": self.version,
            "tenant_id": self.tenant_id,
            "project_id": self.project_id,
            "action_code": self.action_code,
            "resource_type": self.resource_type,
            "resource_id": self.resource_id,
            "resource_scope": dict(self.resource_scope),
            "request_id": self.request_id,
            "trace_id": self.trace_id,
            "public_summary": dict(self.public_summary),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "contract_version": self.contract_version,
        }


def transition_operation(
    record: OperationRecord,
    to_state: OperationState | str,
    *,
    expected_version: int,
    fencing_token: str,
    reason: str,
    now: str | None = None,
    new_fencing_token: str | None = None,
) -> OperationRecord:
    to_state = OperationState(to_state)
    if expected_version != record.version:
        raise OperationTransitionError("OPERATION_VERSION_MISMATCH", "operation version precondition failed")
    if fencing_token != record.fencing_token:
        raise OperationTransitionError("OPERATION_FENCING_MISMATCH", "operation fencing token precondition failed")
    if to_state not in ALLOWED_TRANSITIONS[record.state]:
        raise OperationTransitionError(
            "OPERATION_TRANSITION_FORBIDDEN",
            f"transition from {record.state.value} to {to_state.value} is forbidden",
        )
    return replace(
        record,
        state=to_state,
        version=record.version + 1,
        fencing_token=new_fencing_token or record.fencing_token,
        reason=reason,
        updated_at=now or _now(),
    )
