"""P23 Alert/Incident timeline contract proof."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Mapping

from app.gateway.resource_scope import ResourceScope
from app.observability.alert_rules import AlertState, P23_ALERT_CONTRACT_VERSION
from app.observability.trace_query import safe_deep_link_params


class IncidentState(StrEnum):
    OPEN = "open"
    ACKED = "acked"
    MAINTENANCE = "maintenance"
    RESOLVED = "resolved"


@dataclass(frozen=True)
class AlertRecord:
    alert_id: str
    rule_id: str
    rule_version: str
    state: AlertState
    dedup_grouping_key: str
    scope: ResourceScope
    first_seen: datetime
    last_seen: datetime
    coverage: float
    source_errors: tuple[str, ...]
    reason: str
    ticket: str | None = None
    audit_ref: str | None = None

    def public(self) -> dict[str, Any]:
        return {
            "alert_id": self.alert_id,
            "rule_id": self.rule_id,
            "rule_version": self.rule_version,
            "state": self.state.value,
            "dedup_grouping_key": self.dedup_grouping_key,
            "scope": self.scope.normalized(),
            "first_seen": _aware(self.first_seen).isoformat(),
            "last_seen": _aware(self.last_seen).isoformat(),
            "coverage": self.coverage,
            "source_errors": list(self.source_errors),
            "reason": self.reason,
            "ticket": self.ticket,
            "audit_ref": self.audit_ref,
            "content_included": False,
            "contract_version": P23_ALERT_CONTRACT_VERSION,
        }


@dataclass(frozen=True)
class IncidentTimelineEvent:
    event_type: str
    at: datetime
    actor: str
    reason: str
    ticket: str | None
    data: Mapping[str, Any] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        return {
            "event_type": self.event_type,
            "at": _aware(self.at).isoformat(),
            "actor": self.actor,
            "reason": self.reason,
            "ticket": self.ticket,
            "data": dict(self.data),
        }


@dataclass
class IncidentTimeline:
    incident_id: str
    alert: AlertRecord
    affected_scope: ResourceScope
    state: IncidentState = IncidentState.OPEN
    events: list[IncidentTimelineEvent] = field(default_factory=list)
    recovery_verification_ref: str | None = None

    def link_failed_span(
        self,
        *,
        trace_id: str,
        span_id: str,
        revision_id: str,
        endpoint_id: str | None,
        actor: str,
        reason: str,
        ticket: str | None,
        primary_interactions: int = 3,
    ) -> dict[str, str]:
        if primary_interactions > 3:
            raise ValueError("active_alert_to_failed_span_must_be_within_three_primary_interactions")
        self.alert.scope.assert_same_authority(self.affected_scope)
        link = safe_deep_link_params(
            {
                "trace_id": trace_id,
                "span_id": span_id,
            }
        )
        self.events.append(
            IncidentTimelineEvent(
                event_type="failed_span_linked",
                at=datetime.now(UTC),
                actor=actor,
                reason=reason,
                ticket=ticket,
                data={
                    "failed_trace_span": link,
                    "revision_id": revision_id,
                    "endpoint_id": endpoint_id,
                    "primary_interactions": primary_interactions,
                },
            )
        )
        return link

    def acknowledge(self, *, actor: str, reason: str, ticket: str | None = None) -> None:
        """Minimal OPEN -> ACKED transition."""

        if self.state != IncidentState.OPEN:
            raise ValueError("acknowledge_requires_open_incident")
        self.state = IncidentState.ACKED
        self.events.append(
            IncidentTimelineEvent(
                event_type="acked",
                at=datetime.now(UTC),
                actor=actor,
                reason=reason,
                ticket=ticket,
            )
        )

    def enter_maintenance(self, *, actor: str, reason: str, ticket: str | None = None) -> None:
        """Minimal OPEN/ACKED -> MAINTENANCE transition."""

        if self.state not in {IncidentState.OPEN, IncidentState.ACKED}:
            raise ValueError("maintenance_requires_open_or_acked_incident")
        self.state = IncidentState.MAINTENANCE
        self.events.append(
            IncidentTimelineEvent(
                event_type="maintenance",
                at=datetime.now(UTC),
                actor=actor,
                reason=reason,
                ticket=ticket,
            )
        )

    def resolve(self, *, actor: str, reason: str, ticket: str, recovery_verification_ref: str) -> None:
        if not recovery_verification_ref:
            raise ValueError("resolve_requires_recovery_verification")
        if self.state == IncidentState.RESOLVED:
            # State machine guard: a resolved incident must not be resolved
            # again and must not accumulate duplicate timeline events.
            raise ValueError("incident_already_resolved")
        self.state = IncidentState.RESOLVED
        self.recovery_verification_ref = recovery_verification_ref
        self.events.append(
            IncidentTimelineEvent(
                event_type="resolved",
                at=datetime.now(UTC),
                actor=actor,
                reason=reason,
                ticket=ticket,
                data={"recovery_verification_ref": recovery_verification_ref},
            )
        )

    def public(self) -> dict[str, Any]:
        return {
            "incident_id": self.incident_id,
            "state": self.state.value,
            "alert": self.alert.public(),
            "affected_scope": self.affected_scope.normalized(),
            "events": [event.public() for event in self.events],
            "recovery_verification_ref": self.recovery_verification_ref,
            "content_included": False,
            "contract_version": P23_ALERT_CONTRACT_VERSION,
        }


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)
