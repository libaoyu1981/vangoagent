"""P23 in-memory Alert repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.gateway.resource_scope import ResourceScope
from app.observability.incident_store import AlertRecord
from app.persistence.cursor import CursorCodec
from app.persistence.list_contract import ListEnvelope, ListRequest


@dataclass
class InMemoryAlertRepository:
    cursor_secret: str = "p23-alert-proof-secret"
    alerts: dict[str, AlertRecord] = field(default_factory=dict)

    def upsert(self, alert: AlertRecord) -> None:
        self.alerts[alert.alert_id] = alert

    def get(self, alert_id: str, *, scope: ResourceScope) -> AlertRecord:
        alert = self.alerts[alert_id]
        scope.assert_same_authority(alert.scope)
        return alert

    def list_alerts(self, request: ListRequest) -> ListEnvelope:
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
        scoped = [alert for alert in self.alerts.values() if _matches_scope(request.resource_scope, alert.scope)]
        scoped.sort(key=lambda item: (_aware(item.first_seen).isoformat(), item.alert_id))
        if start_after:
            scoped = [alert for alert in scoped if _tie_breaker(alert) > start_after]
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
            items=tuple(alert.public() for alert in page),
            next_cursor=next_cursor,
            has_more=has_more,
            as_of=as_of,
            resource_scope=request.resource_scope,
            sort=request.sort,
            effective_filters=request.effective_filters,
            request_id=request.request_id,
            backend_id="memory-p23-alert-proof",
        )


def _matches_scope(requested: ResourceScope, actual: ResourceScope) -> bool:
    try:
        requested.assert_same_authority(actual)
    except Exception:
        return False
    return True


def _tie_breaker(alert: AlertRecord) -> str:
    return f"{_aware(alert.first_seen).isoformat()}::{alert.alert_id}"


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)
