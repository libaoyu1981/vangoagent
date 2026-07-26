"""P12 Effect Journal contract for external/data-plane side-effect disposition."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Mapping


class SideEffectClass(StrEnum):
    NONE = "none"
    LOCAL_STATE = "local_state"
    EXTERNAL_WRITE = "external_write"
    NOTIFICATION = "notification"
    IRREVERSIBLE = "irreversible"


class EffectState(StrEnum):
    RECORDED = "recorded"
    VERIFIED = "verified"
    COMPENSATION_PENDING = "compensation_pending"
    COMPENSATED = "compensated"
    MANUAL_ACTION_REQUIRED = "manual_action_required"
    IRREVERSIBLE = "irreversible"


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class EffectRecord:
    effect_id: str
    operation_id: str
    side_effect_class: SideEffectClass
    state: EffectState
    remote_effect_id: str | None
    idempotency_key: str
    reversible_until: str | None
    compensation: str | None
    manual_runbook: str | None
    irreversible_reason: str | None
    owner: str
    verification: Mapping[str, Any]
    created_at: str
    updated_at: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "side_effect_class", SideEffectClass(self.side_effect_class))
        object.__setattr__(self, "state", EffectState(self.state))

    def public(self) -> dict[str, Any]:
        return {
            "effect_id": self.effect_id,
            "operation_id": self.operation_id,
            "side_effect_class": self.side_effect_class.value,
            "state": self.state.value,
            "remote_effect_id": self.remote_effect_id,
            "reversible_until": self.reversible_until,
            "compensation": self.compensation,
            "manual_runbook": self.manual_runbook,
            "irreversible_reason": self.irreversible_reason,
            "owner": self.owner,
            "verification": dict(self.verification),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class InMemoryEffectJournal:
    def __init__(self) -> None:
        self._by_key: dict[tuple[str, str], EffectRecord] = {}

    def record_once(
        self,
        *,
        operation_id: str,
        side_effect_class: SideEffectClass | str,
        idempotency_key: str,
        owner: str,
        remote_effect_id: str | None = None,
        reversible_until: str | None = None,
        compensation: str | None = None,
        manual_runbook: str | None = None,
        irreversible_reason: str | None = None,
        verification: Mapping[str, Any] | None = None,
    ) -> EffectRecord:
        key = (operation_id, idempotency_key)
        existing = self._by_key.get(key)
        if existing:
            return existing
        cls = SideEffectClass(side_effect_class)
        state = EffectState.IRREVERSIBLE if cls == SideEffectClass.IRREVERSIBLE else EffectState.RECORDED
        now = _now()
        record = EffectRecord(
            effect_id=f"effect-{len(self._by_key) + 1}",
            operation_id=operation_id,
            side_effect_class=cls,
            state=state,
            remote_effect_id=remote_effect_id,
            idempotency_key=idempotency_key,
            reversible_until=reversible_until,
            compensation=compensation,
            manual_runbook=manual_runbook,
            irreversible_reason=irreversible_reason,
            owner=owner,
            verification=verification or {"state": "pending"},
            created_at=now,
            updated_at=now,
        )
        self._by_key[key] = record
        return record

    def all(self) -> tuple[EffectRecord, ...]:
        return tuple(self._by_key.values())
