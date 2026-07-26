from __future__ import annotations

import scripts.audit_p23_alert_incident as p23


def _ready_report(status: str = "ready_for_implementation") -> dict[str, object]:
    return {"summary": {"implementation_allowed": True, "preflight_status": status, "ok": True}}


def _blocked_report(status: str) -> dict[str, object]:
    return {"summary": {"implementation_allowed": False, "preflight_status": status, "ok": True}}


def _static_safety(ok: bool = True, *, runtime_wired: bool = False) -> dict[str, object]:
    return {
        "metrics_present": ok,
        "doctor_present": ok,
        "control_doctor_client_present": ok,
        "notification_control_present": True,
        "alert_runtime_wired": runtime_wired,
        "static_safe": ok,
    }


def _complete_blocked_text() -> tuple[str, str]:
    sprint = """
P23 preflight blocked
Do not create or wire Alert Rule evaluator runtime.
Do not enable real notification; stay dry-run/no_telemetry only.
Do not create Incident runtime, ack/resolve/maintenance/silence APIs or persistence.
Do not generate green/healthy status without telemetry coverage.
Do not use missing/partial/stale/no telemetry as zero.
Do not hide notification failure; it must enter retry/DLQ/alert in the future design.
Do not execute automatic rollback, high-risk remediation or external side effects.
Do not cross-link alert to trace/span without P22 scope-safe deep link.
Do not include tenant/PII/high-cardinality values in metric labels.
Do not claim active alert to failed Span ≤3 interactions until P21/P22 are implemented and tested.
P21 Read Model
P22 Trace Workbench
dry-run/no_telemetry
no telemetry/partial/stale
active alert → failed Span
≤3 primary interactions
Notification failure
P12/P26 operation/effect Gate
existing Doctor/metrics summaries
"""
    adr = """
runtime quality cost security queue dependency freshness
scope window as_of coverage source state
no_telemetry partial stale
rule_id
rule_version
owner
severity
threshold
burn rate
evaluation window
notification route
dry-run/reviewed/enabled
runbook
dedup/grouping
ack
silence
maintenance
resolve
actor reason ticket audit
recovery verification
Incident timeline
failed Trace/Span
price catalog
currency
exchange date
retry/DLQ/alert
Automatic action is default closed
P12/P26 operation/effect gate
MTTD
MTTR
"""
    return sprint, adr


def test_p23_preflight_is_ready_after_p21_p22_and_approvals_are_ready() -> None:
    report = p23.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_alert_incident_implementation"
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["rule_evaluator_allowed"] is True
    assert report["summary"]["incident_runtime_allowed"] is True
    assert report["summary"]["real_notification_allowed"] is False
    assert report["summary"]["automatic_action_allowed"] is False
    assert report["summary"]["production_switch_allowed"] is False
    assert report["summary"]["runtime_file_count"] == 9
    assert report["summary"]["proof_file_count"] == 9
    assert report["summary"]["required_proof_file_count"] == 9
    assert report["summary"]["p21_preflight_status"] == "ready_for_overview_read_model_implementation"
    assert report["summary"]["p22_preflight_status"] == "ready_for_trace_query_implementation"
    assert report["summary"]["metrics_present"] is True
    assert report["summary"]["doctor_present"] is True
    assert report["summary"]["control_doctor_client_present"] is True
    assert report["summary"]["notification_control_present"] is True
    assert report["summary"]["alert_runtime_wired"] is False
    assert report["blockers"] == []


def test_p23_text_accepts_ready_dependencies_and_signed_markers() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P23_ALERT_INCIDENT_CONTRACT_APPROVED owner=SRE/Product/Security/Backend
APPROVAL_CONFIRMED::P23_RULE_EVALUATION_POLICY_APPROVED owner=SRE/Data/Product
APPROVAL_CONFIRMED::P23_OWNER_SEVERITY_NOTIFICATION_APPROVED owner=SRE/Product/Security
APPROVAL_CONFIRMED::P23_DEDUP_GROUPING_FLAP_POLICY_APPROVED owner=SRE/QA
APPROVAL_CONFIRMED::P23_ACK_RESOLVE_MAINTENANCE_POLICY_APPROVED owner=SRE/Security/Compliance
APPROVAL_CONFIRMED::P23_NOTIFICATION_DLQ_POLICY_APPROVED owner=SRE/IM
APPROVAL_CONFIRMED::P23_FRONTEND_DRILLDOWN_FLOW_APPROVED owner=Frontend/Product/QA
"""

    result = p23.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _ready_report("ready_for_overview_read_model_implementation"),
        _ready_report("ready_for_trace_query_implementation"),
        _static_safety(),
    )

    assert result["preflight_status"] == "ready_for_alert_incident_implementation"
    assert result["implementation_allowed"] is True
    assert result["rule_evaluator_allowed"] is True
    assert result["incident_runtime_allowed"] is True
    assert result["real_notification_allowed"] is False
    assert result["automatic_action_allowed"] is False
    assert result["production_switch_allowed"] is False
    assert result["blockers"] == []


def test_p23_invalid_notification_and_auto_action_markers_are_not_allowed() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P23_ALERT_INCIDENT_CONTRACT_APPROVED owner=SRE/Product/Security/Backend
APPROVAL_CONFIRMED::P23_RULE_EVALUATION_POLICY_APPROVED owner=SRE/Data/Product
APPROVAL_CONFIRMED::P23_OWNER_SEVERITY_NOTIFICATION_APPROVED owner=SRE/Product/Security
APPROVAL_CONFIRMED::P23_DEDUP_GROUPING_FLAP_POLICY_APPROVED owner=SRE/QA
APPROVAL_CONFIRMED::P23_ACK_RESOLVE_MAINTENANCE_POLICY_APPROVED owner=SRE/Security/Compliance
APPROVAL_CONFIRMED::P23_NOTIFICATION_DLQ_POLICY_APPROVED owner=SRE/IM
APPROVAL_CONFIRMED::P23_FRONTEND_DRILLDOWN_FLOW_APPROVED owner=Frontend/Product/QA
APPROVAL_CONFIRMED::P23_REAL_NOTIFICATION_ENABLE_APPROVED owner=SRE/Product/Security
APPROVAL_CONFIRMED::P23_AUTOMATIC_ROLLBACK_APPROVED owner=SRE/Security
APPROVAL_CONFIRMED::P23_HIGH_RISK_AUTO_REMEDIATION_APPROVED owner=SRE/Security
"""

    result = p23.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _ready_report(),
        _ready_report(),
        _static_safety(),
    )

    assert result["real_notification_allowed"] is False
    assert result["automatic_action_allowed"] is False
    assert any("real notification" in error for error in result["errors"])
    assert any("automatic rollback" in error for error in result["errors"])
    assert any("high-risk auto remediation" in error for error in result["errors"])


def test_p23_preflight_requires_terms_when_dependencies_missing() -> None:
    result = p23.audit_preflight_texts(
        "placeholder",
        "placeholder",
        _blocked_report("p21_blocked"),
        _blocked_report("p22_blocked"),
        _static_safety(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert any("P23 preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
    assert any("ADR missing terms" in error for error in result["errors"])
    assert any("sprint doc missing terms" in error for error in result["errors"])


def test_p23_static_safety_failure_blocks_check() -> None:
    result = p23.audit_preflight_texts(
        *_complete_blocked_text(),
        _blocked_report("p21_blocked"),
        _blocked_report("p22_blocked"),
        _static_safety(ok=False),
    )

    assert any("P23 static safety failed" in error for error in result["errors"])


def test_p23_runtime_wired_while_blocked_is_error() -> None:
    result = p23.audit_preflight_texts(
        *_complete_blocked_text(),
        _blocked_report("p21_blocked"),
        _blocked_report("p22_blocked"),
        _static_safety(runtime_wired=True),
    )

    assert any("P23 alert/incident runtime appears wired" in error for error in result["errors"])


def test_p23_blocked_docs_are_sufficient_for_consistent_fail_closed_state() -> None:
    result = p23.audit_preflight_texts(
        *_complete_blocked_text(),
        _blocked_report("p21_blocked"),
        _blocked_report("p22_blocked"),
        _static_safety(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert result["errors"] == []
