from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.gateway.resource_scope import ResourceScope, ScopeLevel
from app.observability.alert_evaluator import dedup_grouping_key, evaluate_alert_rule
from app.observability.alert_rules import (
    AUTOMATIC_ACTION_ALLOWED,
    PRODUCTION_ALERT_SWITCH_ALLOWED,
    REAL_NOTIFICATION_ALLOWED,
    AlertMetricState,
    AlertRule,
    AlertRuleLifecycle,
    AlertSeverity,
    AlertState,
    MetricSample,
    MetricWindow,
    NotificationRoute,
)
from app.observability.incident_store import AlertRecord, IncidentState, IncidentTimeline
from app.observability.notification_worker import DryRunNotificationWorker, NotificationAttemptState
from app.persistence.alert_repo import InMemoryAlertRepository
from app.persistence.incident_repo import InMemoryIncidentRepository
from app.persistence.list_contract import ListRequest


ROOT = Path(__file__).resolve().parents[1]


def _scope(project_id: str = "project-1") -> ResourceScope:
    return ResourceScope(scope_level=ScopeLevel.PROJECT, tenant_id="tenant-1", project_id=project_id)


def _window() -> MetricWindow:
    now = datetime.now(UTC)
    return MetricWindow(start=now - timedelta(minutes=5), end=now, timezone="UTC")


def _rule(scope: ResourceScope | None = None, *, lifecycle: AlertRuleLifecycle = AlertRuleLifecycle.DRY_RUN) -> AlertRule:
    return AlertRule(
        rule_id="rule-error-rate",
        rule_version="v1",
        owner="sre",
        severity=AlertSeverity.WARNING,
        scope=scope or _scope(),
        metric_name="error_rate",
        threshold=0.1,
        burn_rate=2.0,
        evaluation_window_seconds=300,
        evaluation_policy="dry-run/no_telemetry",
        notification_route=NotificationRoute(route_id="dry-run-route", channel="dry-run", owner="sre"),
        lifecycle=lifecycle,
        runbook_url="runbook://p23/error-rate",
    )


def _sample(
    *,
    scope: ResourceScope | None = None,
    state: AlertMetricState = AlertMetricState.OK,
    value: float | None = 0.25,
) -> MetricSample:
    now = datetime.now(UTC)
    return MetricSample(
        metric_name="error_rate",
        value=value,
        unit="ratio",
        state=state,
        scope=scope or _scope(),
        window=_window(),
        as_of=now,
        coverage=0.8 if state != AlertMetricState.OK else 1.0,
        source="p21_read_model_fixture",
        sample_count=8,
        denominator=10,
        source_errors=("source_timeout",) if state == AlertMetricState.PARTIAL else (),
    )


def _alert(alert_id: str = "alert-1", scope: ResourceScope | None = None) -> AlertRecord:
    now = datetime.now(UTC)
    return AlertRecord(
        alert_id=alert_id,
        rule_id="rule-error-rate",
        rule_version="v1",
        state=AlertState.DRY_RUN,
        dedup_grouping_key="dedup-key",
        scope=scope or _scope(),
        first_seen=now,
        last_seen=now,
        coverage=1.0,
        source_errors=(),
        reason="threshold_exceeded",
    )


def test_missing_or_partial_metric_is_not_zero_filled() -> None:
    with pytest.raises(ValueError, match="must_not_be_zero"):
        _sample(state=AlertMetricState.NO_TELEMETRY, value=0)

    result = evaluate_alert_rule(_rule(), _sample(state=AlertMetricState.NO_TELEMETRY, value=None))

    assert result.state == AlertState.NO_TELEMETRY
    assert result.notification_planned is False
    assert result.public()["content_included"] is False


def test_forbidden_metric_state_never_enters_threshold_comparison() -> None:
    with_value = evaluate_alert_rule(_rule(), _sample(state=AlertMetricState.FORBIDDEN, value=0.25))
    without_value = evaluate_alert_rule(_rule(), _sample(state=AlertMetricState.FORBIDDEN, value=None))

    for result in (with_value, without_value):
        assert result.state == AlertState.FORBIDDEN
        assert result.reason == "forbidden"
        assert result.notification_planned is False
        assert result.notification_sent is False
    # A forbidden sample with value above threshold must not alert, and a
    # forbidden sample without value must not read as "recovered".
    assert with_value.reason != "threshold_exceeded"
    assert without_value.reason != "below_threshold"


def test_unsupported_metric_state_never_enters_threshold_comparison() -> None:
    with_value = evaluate_alert_rule(_rule(), _sample(state=AlertMetricState.UNSUPPORTED, value=0.25))
    without_value = evaluate_alert_rule(_rule(), _sample(state=AlertMetricState.UNSUPPORTED, value=None))

    for result in (with_value, without_value):
        assert result.state == AlertState.UNSUPPORTED
        assert result.reason == "unsupported"
        assert result.notification_planned is False
        assert result.notification_sent is False
    assert with_value.reason != "threshold_exceeded"
    assert without_value.reason != "below_threshold"


def test_dry_run_alert_evaluation_has_no_notification_send_or_auto_action() -> None:
    result = evaluate_alert_rule(_rule(), _sample())

    assert result.state == AlertState.DRY_RUN
    assert result.notification_planned is True
    assert result.notification_sent is False
    assert result.automatic_action_allowed is False
    assert REAL_NOTIFICATION_ALLOWED is False
    assert AUTOMATIC_ACTION_ALLOWED is False
    assert PRODUCTION_ALERT_SWITCH_ALLOWED is False


def test_dedup_grouping_key_is_scope_and_window_bound() -> None:
    same = dedup_grouping_key(rule=_rule(), sample=_sample())
    other_scope = _scope("project-2")
    different = dedup_grouping_key(rule=_rule(other_scope), sample=_sample(scope=other_scope))

    assert same != different


def test_notification_failure_enters_dlq_without_real_send() -> None:
    worker = DryRunNotificationWorker()
    attempt = worker.dispatch(_alert(), route_id="dry-run-route", owner="sre", simulate_failure=True)

    assert attempt.sent is False
    assert attempt.state.value == "dlq"
    assert len(worker.dlq) == 1
    assert worker.dlq[0].self_loop_guard is True


def test_duplicate_dispatch_is_idempotent_by_dedup_key() -> None:
    worker = DryRunNotificationWorker()
    first = worker.dispatch(_alert(), route_id="dry-run-route", owner="sre")
    duplicate = worker.dispatch(_alert(), route_id="dry-run-route", owner="sre")

    assert duplicate is first
    assert len(worker.attempts) == 1
    assert first.state == NotificationAttemptState.DRY_RUN


def test_redispatch_after_dlq_takes_retry_path_without_real_send() -> None:
    worker = DryRunNotificationWorker()
    failed = worker.dispatch(_alert(), route_id="route-b", owner="sre", simulate_failure=True)
    retry = worker.dispatch(_alert(), route_id="route-b", owner="sre")

    assert failed.state == NotificationAttemptState.DLQ
    assert retry.state == NotificationAttemptState.RETRY
    assert retry.reason == "retry_after_dlq"
    assert retry.sent is False
    assert len(worker.attempts) == 2
    assert len(worker.dlq) == 1


def test_incident_timeline_links_failed_span_within_three_interactions_and_requires_verification() -> None:
    timeline = IncidentTimeline(incident_id="incident-1", alert=_alert(), affected_scope=_scope())
    link = timeline.link_failed_span(
        trace_id="trace-1",
        span_id="span-1",
        revision_id="rev-1",
        endpoint_id="endpoint-1",
        actor="sre",
        reason="investigate",
        ticket="TICKET-1",
        primary_interactions=3,
    )

    assert link["trace_id"] == "trace-1"
    assert link["span_id"] == "span-1"
    assert timeline.public()["events"][0]["data"]["primary_interactions"] == 3
    with pytest.raises(ValueError, match="resolve_requires_recovery_verification"):
        timeline.resolve(actor="sre", reason="done", ticket="TICKET-1", recovery_verification_ref="")


def test_incident_state_machine_guards_repeat_resolve_and_gives_ack_maintenance_entry() -> None:
    timeline = IncidentTimeline(incident_id="incident-1", alert=_alert(), affected_scope=_scope())
    timeline.acknowledge(actor="sre", reason="triaged", ticket="TICKET-1")
    assert timeline.state == IncidentState.ACKED
    timeline.enter_maintenance(actor="sre", reason="planned-window", ticket="TICKET-1")
    assert timeline.state == IncidentState.MAINTENANCE
    timeline.resolve(actor="sre", reason="fixed", ticket="TICKET-1", recovery_verification_ref="verify-1")
    event_count = len(timeline.events)

    with pytest.raises(ValueError, match="incident_already_resolved"):
        timeline.resolve(actor="sre", reason="again", ticket="TICKET-1", recovery_verification_ref="verify-2")
    assert len(timeline.events) == event_count
    assert timeline.recovery_verification_ref == "verify-1"
    with pytest.raises(ValueError, match="acknowledge_requires_open_incident"):
        timeline.acknowledge(actor="sre", reason="late-ack")
    with pytest.raises(ValueError, match="maintenance_requires_open_or_acked_incident"):
        timeline.enter_maintenance(actor="sre", reason="late-maintenance")


def test_alert_and_incident_repositories_are_cursor_and_scope_bound() -> None:
    alert_repo = InMemoryAlertRepository()
    incident_repo = InMemoryIncidentRepository()
    alert_repo.upsert(_alert("alert-1", _scope("project-1")))
    alert_repo.upsert(_alert("alert-2", _scope("project-2")))
    incident_repo.put(IncidentTimeline(incident_id="incident-1", alert=_alert("alert-1", _scope("project-1")), affected_scope=_scope("project-1")))
    request = ListRequest(
        subject_id="user-1",
        credential_or_capability_version="cap-v1",
        resource_scope=_scope("project-1"),
        effective_filters={"state": "dry-run"},
        limit=1,
        request_id="request-1",
    )

    alerts = alert_repo.list_alerts(request).public()
    incidents = incident_repo.list_incidents(request).public()

    assert [item["alert_id"] for item in alerts["items"]] == ["alert-1"]
    assert [item["incident_id"] for item in incidents["items"]] == ["incident-1"]


def test_p23_frontend_and_helpers_keep_runtime_closed() -> None:
    alerts_view = (ROOT / "web/apps/web-antd/src/views/superagent/control-v2/views/project/observe/AlertsView.vue").read_text(
        encoding="utf-8"
    )
    eval_helper = (ROOT / "scripts/p23_alert_rule_eval.py").read_text(encoding="utf-8")
    notification_helper = (ROOT / "scripts/p23_notification_probe.py").read_text(encoding="utf-8")

    assert "productionSwitchAllowed = false" in alerts_view
    assert "realNotificationAllowed = false" in alerts_view
    assert "automaticActionAllowed = false" in alerts_view
    assert "does not create production" in eval_helper
    assert "never sends real notification" in notification_helper
