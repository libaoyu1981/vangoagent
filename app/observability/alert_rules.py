"""P23 Alert Rule and metric contracts.

This module is a local/non-production P23-R0 proof.  It defines versioned
Alert Rule, metric and alert state contracts without wiring production rule
evaluation, real notification or automatic remediation.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Mapping

from app.gateway.resource_scope import ResourceScope


P23_ALERT_CONTRACT_VERSION = "cpv2-p23-r0-alert-incident-v1"
REAL_NOTIFICATION_ALLOWED = False
AUTOMATIC_ACTION_ALLOWED = False
PRODUCTION_ALERT_SWITCH_ALLOWED = False


class AlertMetricState(StrEnum):
    OK = "ok"
    NO_TELEMETRY = "no_telemetry"
    PARTIAL = "partial"
    STALE = "stale"
    FORBIDDEN = "forbidden"
    UNSUPPORTED = "unsupported"
    SOURCE_ERROR = "source_error"


class AlertSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class AlertRuleLifecycle(StrEnum):
    DRY_RUN = "dry-run"
    REVIEWED = "reviewed"
    ENABLED = "enabled"
    SUPERSEDED = "superseded"


class AlertState(StrEnum):
    DRY_RUN = "dry-run"
    ACTIVE = "active"
    ACK = "ack"
    SILENCE = "silence"
    MAINTENANCE = "maintenance"
    RESOLVE = "resolve"
    EXPIRED = "expired"
    NO_TELEMETRY = "no_telemetry"
    PARTIAL = "partial"
    STALE = "stale"
    FORBIDDEN = "forbidden"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True)
class MetricWindow:
    start: datetime
    end: datetime
    timezone: str

    @property
    def public(self) -> dict[str, str]:
        return {
            "from": _aware(self.start).isoformat(),
            "to": _aware(self.end).isoformat(),
            "timezone": self.timezone,
        }


@dataclass(frozen=True)
class MetricSample:
    metric_name: str
    value: float | None
    unit: str
    state: AlertMetricState
    scope: ResourceScope
    window: MetricWindow
    as_of: datetime
    coverage: float
    source: str
    sample_count: int
    denominator: int
    source_errors: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.state != AlertMetricState.OK and self.value == 0:
            raise ValueError("missing_partial_or_stale_metric_must_not_be_zero_filled")
        if self.coverage < 0 or self.coverage > 1:
            raise ValueError("coverage_must_be_between_0_and_1")

    def public(self) -> dict[str, Any]:
        return {
            "metric_name": self.metric_name,
            "value": self.value,
            "unit": self.unit,
            "state": self.state.value,
            "scope": self.scope.normalized(),
            "window": self.window.public,
            "as_of": _aware(self.as_of).isoformat(),
            "coverage": self.coverage,
            "source": self.source,
            "sample_count": self.sample_count,
            "denominator": self.denominator,
            "source_errors": list(self.source_errors),
            "content_included": False,
        }


@dataclass(frozen=True)
class NotificationRoute:
    route_id: str
    channel: str
    owner: str
    dry_run: bool = True

    def __post_init__(self) -> None:
        if not self.dry_run and not REAL_NOTIFICATION_ALLOWED:
            raise ValueError("real_notification_not_approved_in_p23")


@dataclass(frozen=True)
class AlertRule:
    rule_id: str
    rule_version: str
    owner: str
    severity: AlertSeverity
    scope: ResourceScope
    metric_name: str
    threshold: float
    burn_rate: float
    evaluation_window_seconds: int
    evaluation_policy: str
    notification_route: NotificationRoute
    lifecycle: AlertRuleLifecycle
    runbook_url: str
    contract_version: str = P23_ALERT_CONTRACT_VERSION
    labels: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.evaluation_window_seconds <= 0:
            raise ValueError("evaluation_window_required")
        if any(_is_high_cardinality_label(key, value) for key, value in self.labels.items()):
            raise ValueError("metric_labels_must_not_include_tenant_pii_or_high_cardinality_scope")

    @property
    def immutable_identity(self) -> tuple[str, str]:
        return (self.rule_id, self.rule_version)

    def public(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "rule_version": self.rule_version,
            "owner": self.owner,
            "severity": self.severity.value,
            "scope": self.scope.normalized(),
            "metric_name": self.metric_name,
            "threshold": self.threshold,
            "burn_rate": self.burn_rate,
            "evaluation_window_seconds": self.evaluation_window_seconds,
            "evaluation_policy": self.evaluation_policy,
            "notification_route": {
                "route_id": self.notification_route.route_id,
                "channel": self.notification_route.channel,
                "owner": self.notification_route.owner,
                "dry_run": self.notification_route.dry_run,
            },
            "lifecycle": self.lifecycle.value,
            "runbook_url": self.runbook_url,
            "contract_version": self.contract_version,
        }


def metric_identity_digest(sample: MetricSample) -> str:
    payload = {
        "metric_name": sample.metric_name,
        "scope": sample.scope.normalized(),
        "window": sample.window.public,
        "state": sample.state.value,
        "source": sample.source,
        "as_of": _aware(sample.as_of).isoformat(),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _is_high_cardinality_label(key: str, value: str) -> bool:
    lowered = f"{key}:{value}".lower()
    if any(term in lowered for term in ("tenant", "project_id", "trace_id", "span_id", "email", "phone", "token", "secret")):
        return True
    return len(value) > 64


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


assert REAL_NOTIFICATION_ALLOWED is False
assert AUTOMATIC_ACTION_ALLOWED is False
assert PRODUCTION_ALERT_SWITCH_ALLOWED is False
