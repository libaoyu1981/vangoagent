"""P23 in-memory Incident repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.gateway.resource_scope import ResourceScope
from app.observability.incident_store import IncidentTimeline
from app.persistence.cursor import CursorCodec
from app.persistence.list_contract import ListEnvelope, ListRequest


@dataclass
class InMemoryIncidentRepository:
    cursor_secret: str = "p23-incident-proof-secret"
    incidents: dict[str, IncidentTimeline] = field(default_factory=dict)

    def put(self, incident: IncidentTimeline) -> None:
        self.incidents[incident.incident_id] = incident

    def get(self, incident_id: str, *, scope: ResourceScope) -> IncidentTimeline:
        incident = self.incidents[incident_id]
        scope.assert_same_authority(incident.affected_scope)
        return incident

    def list_incidents(self, request: ListRequest) -> ListEnvelope:
        codec = CursorCodec(self.cursor_secret)
        as_of = request.as_of or datetime.now(UTC).isoformat()
        start_after = ""
        if request.cursor:
            binding = codec.decode_and_validate(
                request.cursor,
                expected_subject_id=request.subject_id,
                expected_credential_or_capability_version=request.credential_or_capability_version,
                expected_resource_scope=request.resource_scope,
                expected_effective_filter_digest=request.filter_digest,
                expected_sort=request.sort,
            )
            start_after = binding.tie_breaker
        scoped = [incident for incident in self.incidents.values() if _matches_scope(request.resource_scope, incident.affected_scope)]
        scoped.sort(key=lambda item: (_incident_time(item), item.incident_id))
        if start_after:
            scoped = [incident for incident in scoped if _tie_breaker(incident) > start_after]
        page = scoped[: request.limit]
        has_more = len(scoped) > len(page)
        next_cursor = None
        if has_more and page:
            binding = codec.new_binding(
                subject_id=request.subject_id,
                credential_or_capability_version=request.credential_or_capability_version,
                resource_scope=request.resource_scope,
                effective_filter_digest=request.filter_digest,
                sort=request.sort,
                as_of=as_of,
                tie_breaker=_tie_breaker(page[-1]),
            )
            next_cursor = codec.encode(binding)
        return ListEnvelope(
            items=tuple(incident.public() for incident in page),
            next_cursor=next_cursor,
            has_more=has_more,
            as_of=as_of,
            resource_scope=request.resource_scope,
            sort=request.sort,
            effective_filters=request.effective_filters,
            request_id=request.request_id,
            backend_id="memory-p23-incident-proof",
        )


def _matches_scope(requested: ResourceScope, actual: ResourceScope) -> bool:
    try:
        requested.assert_same_authority(actual)
    except Exception:
        return False
    return True


def _incident_time(incident: IncidentTimeline) -> str:
    if incident.events:
        value = incident.events[0].at
    else:
        value = incident.alert.first_seen
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()


def _tie_breaker(incident: IncidentTimeline) -> str:
    return f"{_incident_time(incident)}::{incident.incident_id}"
