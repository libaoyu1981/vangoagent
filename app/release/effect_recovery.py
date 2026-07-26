"""P26 Effect Journal compensation and recovery verification proof."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class EffectDisposition(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    COMPENSATION_PENDING = "compensation_pending"
    COMPENSATION_SUCCEEDED = "compensation_succeeded"
    COMPENSATION_FAILED = "compensation_failed"
    DLQ = "DLQ"
    MANUAL_ACTION_REQUIRED = "manual_action_required"
    IRREVERSIBLE = "irreversible"


@dataclass(frozen=True)
class EffectJournalEntry:
    effect_id: str
    effect_owner: str
    remote_effect_id: str
    idempotency_key: str
    side_effect_class: str
    reversible_until: str | None
    compensation_handler: str | None
    manual_runbook: str | None
    irreversible_reason: str | None
    ticket: str
    verification_state: str
    disposition: EffectDisposition

    def __post_init__(self) -> None:
        if not all((self.effect_owner, self.remote_effect_id, self.idempotency_key, self.side_effect_class, self.ticket)):
            raise ValueError("effect_journal_requires_owner_remote_id_idempotency_class_ticket")
        if self.disposition == EffectDisposition.IRREVERSIBLE and not self.irreversible_reason:
            raise ValueError("irreversible_effect_requires_reason")
        if self.disposition == EffectDisposition.MANUAL_ACTION_REQUIRED and not self.manual_runbook:
            raise ValueError("manual_action_required_requires_manual_runbook")
        if self.disposition == EffectDisposition.COMPENSATION_PENDING and not self.compensation_handler:
            raise ValueError("compensation_pending_requires_compensation_handler")

    @property
    def recovery_complete(self) -> bool:
        terminal = {
            EffectDisposition.COMPENSATION_SUCCEEDED,
            EffectDisposition.IRREVERSIBLE,
            EffectDisposition.SUCCEEDED,
        }
        return self.disposition in terminal and self.verification_state == "verification=passed"

    def public(self) -> dict[str, Any]:
        return {
            "effect_id": self.effect_id,
            "effect_owner": self.effect_owner,
            "remote_effect_id": self.remote_effect_id,
            "idempotency_key": self.idempotency_key,
            "side_effect_class": self.side_effect_class,
            "reversible_until": self.reversible_until,
            "compensation_handler": self.compensation_handler,
            "manual_runbook": self.manual_runbook,
            "irreversible_reason": self.irreversible_reason,
            "ticket": self.ticket,
            "verification_state": self.verification_state,
            "disposition": self.disposition.value,
            "manual_action_required": self.disposition == EffectDisposition.MANUAL_ACTION_REQUIRED,
            "irreversible": self.disposition == EffectDisposition.IRREVERSIBLE,
            "recovery_complete": self.recovery_complete,
        }


@dataclass(frozen=True)
class RecoveryVerification:
    verification_id: str
    alert_ref: str
    trace_ref: str
    eval_ref: str
    release_ref: str
    audit_ref: str
    evidence_ref: str
    runbook_ref: str
    verification_state: str

    def can_close_incident(self, effects: tuple[EffectJournalEntry, ...]) -> bool:
        return self.verification_state == "verification=passed" and all(effect.recovery_complete for effect in effects)

    def public(self, effects: tuple[EffectJournalEntry, ...]) -> dict[str, Any]:
        return {
            "verification_id": self.verification_id,
            "alert": self.alert_ref,
            "trace": self.trace_ref,
            "eval": self.eval_ref,
            "release": self.release_ref,
            "audit": self.audit_ref,
            "evidence": self.evidence_ref,
            "runbook": self.runbook_ref,
            "verification_state": self.verification_state,
            "incident_close_allowed": self.can_close_incident(effects),
        }
