"""Read-only P23 dry-run Alert Rule evaluation helper.

This helper evaluates fixture metrics only.  It does not create production
rules, send notifications, write incidents or execute automatic actions.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta

from app.gateway.resource_scope import ResourceScope, ScopeLevel
from app.observability.alert_evaluator import evaluate_alert_rule
from app.observability.alert_rules import (
    AlertMetricState,
    AlertRule,
    AlertRuleLifecycle,
    AlertSeverity,
    MetricSample,
    MetricWindow,
    NotificationRoute,
)


def build_fixture_result() -> dict[str, object]:
    now = datetime.now(UTC)
    scope = ResourceScope(scope_level=ScopeLevel.PROJECT, tenant_id="tenant-1", project_id="project-1")
    window = MetricWindow(start=now - timedelta(minutes=5), end=now, timezone="UTC")
    sample = MetricSample(
        metric_name="error_rate",
        value=0.25,
        unit="ratio",
        state=AlertMetricState.OK,
        scope=scope,
        window=window,
        as_of=now,
        coverage=1.0,
        source="p21_read_model_fixture",
        sample_count=10,
        denominator=10,
    )
    rule = AlertRule(
        rule_id="rule-error-rate",
        rule_version="v1",
        owner="sre",
        severity=AlertSeverity.WARNING,
        scope=scope,
        metric_name="error_rate",
        threshold=0.1,
        burn_rate=2.0,
        evaluation_window_seconds=300,
        evaluation_policy="dry-run/no_telemetry",
        notification_route=NotificationRoute(route_id="dry-run-route", channel="dry-run", owner="sre"),
        lifecycle=AlertRuleLifecycle.DRY_RUN,
        runbook_url="runbook://p23/error-rate",
    )
    return evaluate_alert_rule(rule, sample, now=now).public()


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate a P23 fixture alert rule in dry-run mode.")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    args = parser.parse_args()
    result = build_fixture_result()
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
