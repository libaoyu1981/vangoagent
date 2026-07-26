"""P23 dry-run Alert Rule evaluation proof.

The evaluator is deterministic and side-effect free.  It can produce dry-run
Alert records for fixture tests, but it never sends notifications and never
executes automatic rollback/remediation.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.gateway.resource_scope import ResourceScope
from app.observability.alert_rules import (
    AUTOMATIC_ACTION_ALLOWED,
    P23_ALERT_CONTRACT_VERSION,
    REAL_NOTIFICATION_ALLOWED,
    AlertMetricState,
    AlertRule,
    AlertRuleLifecycle,
    AlertState,
    MetricSample,
)


@dataclass(frozen=True)
class AlertEvaluationResult:
    rule_id: str
    rule_version: str
    state: AlertState
    severity: str
    dedup_grouping_key: str
    scope: ResourceScope
    window: dict[str, str]
    as_of: str
    coverage: float
    source: str
    reason: str
    notification_planned: bool
    notification_sent: bool = False
    automatic_action_allowed: bool = False
    contract_version: str = P23_ALERT_CONTRACT_VERSION

    def public(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "rule_version": self.rule_version,
            "state": self.state.value,
            "severity": self.severity,
            "dedup_grouping_key": self.dedup_grouping_key,
            "scope": self.scope.normalized(),
            "window": self.window,
            "as_of": self.as_of,
            "coverage": self.coverage,
            "source": self.source,
            "reason": self.reason,
            "notification_planned": self.notification_planned,
            "notification_sent": self.notification_sent,
            "automatic_action_allowed": self.automatic_action_allowed,
            "content_included": False,
            "contract_version": self.contract_version,
        }


def evaluate_alert_rule(rule: AlertRule, sample: MetricSample, *, now: datetime | None = None) -> AlertEvaluationResult:
    """Evaluate one rule against one metric sample without side effects."""

    if rule.metric_name != sample.metric_name:
        raise ValueError("rule_metric_mismatch")
    rule.scope.assert_same_authority(sample.scope)
    effective_now = now or datetime.now(UTC)
    if sample.state == AlertMetricState.NO_TELEMETRY:
        state = AlertState.NO_TELEMETRY
        reason = "no_telemetry"
        planned = False
    elif sample.state in {AlertMetricState.PARTIAL, AlertMetricState.SOURCE_ERROR}:
        state = AlertState.PARTIAL
        reason = "partial_or_source_error"
        planned = False
    elif sample.state == AlertMetricState.STALE:
        state = AlertState.STALE
        reason = "stale"
        planned = False
    elif sample.state == AlertMetricState.FORBIDDEN:
        # Forbidden metric access must never enter threshold comparison:
        # neither an alert nor an implicit "recovered" may be derived from it.
        state = AlertState.FORBIDDEN
        reason = "forbidden"
        planned = False
    elif sample.state == AlertMetricState.UNSUPPORTED:
        # Unsupported metric sources must never enter threshold comparison.
        state = AlertState.UNSUPPORTED
        reason = "unsupported"
        planned = False
    elif sample.value is not None and sample.value >= rule.threshold:
        state = AlertState.DRY_RUN if rule.lifecycle != AlertRuleLifecycle.ENABLED else AlertState.ACTIVE
        reason = "threshold_exceeded"
        planned = rule.notification_route.dry_run
    else:
        state = AlertState.EXPIRED
        reason = "below_threshold"
        planned = False
    return AlertEvaluationResult(
        rule_id=rule.rule_id,
        rule_version=rule.rule_version,
        state=state,
        severity=rule.severity.value,
        dedup_grouping_key=dedup_grouping_key(rule=rule, sample=sample),
        scope=sample.scope,
        window=sample.window.public,
        as_of=(effective_now if effective_now.tzinfo else effective_now.replace(tzinfo=UTC)).isoformat(),
        coverage=sample.coverage,
        source=sample.source,
        reason=reason,
        notification_planned=planned,
        notification_sent=False,
        automatic_action_allowed=AUTOMATIC_ACTION_ALLOWED,
    )


def dedup_grouping_key(*, rule: AlertRule, sample: MetricSample) -> str:
    payload = {
        "rule_id": rule.rule_id,
        "rule_version": rule.rule_version,
        "scope": sample.scope.normalized(),
        "metric": sample.metric_name,
        "window": sample.window.public,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


assert REAL_NOTIFICATION_ALLOWED is False
assert AUTOMATIC_ACTION_ALLOWED is False
