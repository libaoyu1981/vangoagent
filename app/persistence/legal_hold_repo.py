"""P28 in-memory Legal Hold repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class LegalHoldRecord:
    hold_id: str
    scope: str
    data_class: str
    owner: str
    reason: str
    ticket: str
    active: bool = True

    def public(self) -> dict[str, object]:
        return {
            "hold_id": self.hold_id,
            "scope": self.scope,
            "data class": self.data_class,
            "owner": self.owner,
            "reason": self.reason,
            "ticket": self.ticket,
            "Legal Hold": self.active,
            "rollback_can_disable": False,
        }


@dataclass
class InMemoryLegalHoldRepository:
    holds: dict[str, LegalHoldRecord] = field(default_factory=dict)

    def put(self, hold: LegalHoldRecord) -> None:
        self.holds[hold.hold_id] = hold

    def active_for_scope(self, scope: str) -> tuple[LegalHoldRecord, ...]:
        return tuple(hold for hold in self.holds.values() if hold.scope == scope and hold.active)
