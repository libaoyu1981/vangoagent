"""P12 operation dispatcher proof.

This dispatcher consumes an already-committed outbox message and records a
single Effect Journal entry.  It does not call external providers.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.persistence.effect_journal import InMemoryEffectJournal, SideEffectClass
from app.persistence.outbox import InMemoryOutbox, OutboxMessage


@dataclass(slots=True)
class OperationDispatcher:
    outbox: InMemoryOutbox
    effect_journal: InMemoryEffectJournal
    owner: str = "p12-local-dispatcher"

    def dispatch_once(self, *, lease_owner: str = "p12-worker") -> dict | None:
        message = self.outbox.lease(owner=lease_owner)
        if message is None:
            return None
        record = self._record_effect(message)
        updated = self.outbox.mark_succeeded(message.message_id, fencing_token=message.fencing_token)
        return {
            "message": updated.public(),
            "effect": record.public(),
            "external_call_executed": False,
        }

    def _record_effect(self, message: OutboxMessage):
        envelope = dict(message.dispatch_envelope)
        return self.effect_journal.record_once(
            operation_id=message.operation_id,
            side_effect_class=envelope.get("side_effect_class") or SideEffectClass.LOCAL_STATE,
            idempotency_key=str(envelope.get("idempotency_key") or message.message_id),
            owner=str(envelope.get("owner") or self.owner),
            remote_effect_id=envelope.get("remote_effect_id"),
            reversible_until=envelope.get("reversible_until"),
            compensation=envelope.get("compensation"),
            manual_runbook=envelope.get("manual_runbook"),
            irreversible_reason=envelope.get("irreversible_reason"),
            verification=envelope.get("verification") or {"state": "pending"},
        )


def dispatch_once(dispatcher: OperationDispatcher, *, lease_owner: str = "p12-worker") -> dict | None:
    return dispatcher.dispatch_once(lease_owner=lease_owner)
