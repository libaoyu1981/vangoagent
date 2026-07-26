"""P23 monitoring / alert / incident preflight gate.

This script is read-only. It prevents real notifications, production rule
evaluation, ack/resolve APIs and automatic actions before P23-R0 local proof
and later production gates are explicitly approved.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import scripts.audit_p21_overview_read_model as p21
import scripts.audit_p22_trace_query_workbench as p22


ROOT = Path(__file__).resolve().parents[1]
P23_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p23-alert-incident-adr-2026-07-12.md"
P23_SPRINT = ROOT / "docs" / "sprints" / "sprint-58-cpv2-p23-monitoring-alerts-incidents.md"
PROMETHEUS = ROOT / "app" / "observability" / "prometheus.py"
GATEWAY_MAIN = ROOT / "app" / "gateway" / "main.py"
CONTROL_API = ROOT / "web" / "apps" / "web-antd" / "src" / "api" / "superagent" / "control.ts"
AUTOMATION_IM_SAFETY = ROOT / "app" / "gateway" / "automation_im_safety.py"
R0_PROOF_VIEW = (
    ROOT
    / "web"
    / "apps"
    / "web-antd"
    / "src"
    / "views"
    / "superagent"
    / "control-v2"
    / "components"
    / "R0ProofView.vue"
)

P23_RUNTIME_CANDIDATE_FILES = (
    ROOT / "app" / "observability" / "alert_rules.py",
    ROOT / "app" / "observability" / "alert_evaluator.py",
    ROOT / "app" / "observability" / "incident_store.py",
    ROOT / "app" / "observability" / "notification_worker.py",
    ROOT / "app" / "persistence" / "alert_repo.py",
    ROOT / "app" / "persistence" / "incident_repo.py",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "views" / "project" / "observe" / "AlertsView.vue",
    ROOT / "scripts" / "p23_alert_rule_eval.py",
    ROOT / "scripts" / "p23_notification_probe.py",
)
P23_REQUIRED_PROOF_FILES = P23_RUNTIME_CANDIDATE_FILES

REQUIRED_APPROVAL_MARKERS = (
    (
        "P23_ALERT_INCIDENT_CONTRACT_APPROVED",
        "P23_ALERT_INCIDENT_CONTRACT",
        "Alert/Incident object contract is not approved",
    ),
    (
        "P23_RULE_EVALUATION_POLICY_APPROVED",
        "P23_RULE_EVALUATION_POLICY",
        "rule evaluation policy is not approved",
    ),
    (
        "P23_OWNER_SEVERITY_NOTIFICATION_APPROVED",
        "P23_OWNER_SEVERITY_NOTIFICATION",
        "owner/severity/notification route is not approved",
    ),
    (
        "P23_DEDUP_GROUPING_FLAP_POLICY_APPROVED",
        "P23_DEDUP_GROUPING_FLAP_POLICY",
        "dedup/grouping/flap policy is not approved",
    ),
    (
        "P23_ACK_RESOLVE_MAINTENANCE_POLICY_APPROVED",
        "P23_ACK_RESOLVE_MAINTENANCE_POLICY",
        "ack/resolve/maintenance/silence policy is not approved",
    ),
    (
        "P23_NOTIFICATION_DLQ_POLICY_APPROVED",
        "P23_NOTIFICATION_DLQ_POLICY",
        "notification/DLQ policy is not approved",
    ),
    (
        "P23_FRONTEND_DRILLDOWN_FLOW_APPROVED",
        "P23_FRONTEND_DRILLDOWN_FLOW",
        "frontend drilldown flow is not approved",
    ),
)

REQUIRED_STOP_LINES = (
    "Do not create or wire Alert Rule evaluator runtime.",
    "Do not enable real notification; stay dry-run/no_telemetry only.",
    "Do not create Incident runtime, ack/resolve/maintenance/silence APIs or persistence.",
    "Do not generate green/healthy status without telemetry coverage.",
    "Do not use missing/partial/stale/no telemetry as zero.",
    "Do not hide notification failure; it must enter retry/DLQ/alert in the future design.",
    "Do not execute automatic rollback, high-risk remediation or external side effects.",
    "Do not cross-link alert to trace/span without P22 scope-safe deep link.",
    "Do not include tenant/PII/high-cardinality values in metric labels.",
    "Do not claim active alert to failed Span ≤3 interactions until P21/P22 are implemented and tested.",
)
REQUIRED_ADR_TERMS = (
    "runtime",
    "quality",
    "cost",
    "security",
    "queue",
    "dependency",
    "freshness",
    "scope",
    "window",
    "as_of",
    "coverage",
    "source",
    "state",
    "no_telemetry",
    "partial",
    "stale",
    "rule_id",
    "rule_version",
    "owner",
    "severity",
    "threshold",
    "burn rate",
    "evaluation window",
    "notification route",
    "dry-run/reviewed/enabled",
    "runbook",
    "dedup/grouping",
    "ack",
    "silence",
    "maintenance",
    "resolve",
    "actor",
    "reason",
    "ticket",
    "audit",
    "recovery verification",
    "Incident timeline",
    "failed Trace/Span",
    "price catalog",
    "currency",
    "exchange date",
    "retry/DLQ/alert",
    "Automatic action is default closed",
    "P12/P26 operation/effect gate",
    "MTTD",
    "MTTR",
)
REQUIRED_SPRINT_TERMS = (
    "P23 preflight blocked",
    "P21 Read Model",
    "P22 Trace Workbench",
    "dry-run/no_telemetry",
    "no telemetry/partial/stale",
    "active alert → failed Span",
    "≤3 primary interactions",
    "Notification failure",
    "P12/P26 operation/effect Gate",
    "existing Doctor/metrics summaries",
)


@dataclass(frozen=True)
class P23Blocker:
    id: str
    status: str
    reason: str


def _rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _display_path(path: Path) -> str:
    try:
        return _rel(path)
    except ValueError:
        return str(path)


def _read_required(path: Path, errors: list[str]) -> str:
    if not path.exists():
        errors.append(f"missing required artifact: {_rel(path)}")
        return ""
    return path.read_text(encoding="utf-8")


def _summary(report: dict[str, Any]) -> dict[str, Any]:
    summary = report.get("summary", {})
    return summary if isinstance(summary, dict) else {}


def _implementation_allowed(report: dict[str, Any]) -> bool:
    return bool(_summary(report).get("implementation_allowed"))


def _approval_confirmed(text: str, marker: str) -> bool:
    return re.search(rf"(?m)^APPROVAL_CONFIRMED::{re.escape(marker)}\s+owner=", text) is not None


def _missing_terms(text: str, terms: tuple[str, ...]) -> list[str]:
    return [term for term in terms if term not in text]


def _proof_vue_files(paths: tuple[Path, ...]) -> list[Path]:
    files: set[Path] = set()
    for path in paths:
        if path.is_file() and path.suffix == ".vue":
            files.add(path)
        elif path.is_dir():
            files.update(path.rglob("*.vue"))
    return sorted(path for path in files if not path.name.endswith("Shell.vue"))


def audit_r0_shared_component(path: Path = R0_PROOF_VIEW) -> list[str]:
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    missing = _missing_terms(
        text,
        ("<CapabilityGate", 'state="unsupported"', 'v-for="action in closedActions"'),
    )
    return (
        [f"shared R0 proof component {_display_path(path)} missing fail-closed terms: {', '.join(missing)}"]
        if missing
        else []
    )


def audit_r0_vue_proof_files(paths: tuple[Path, ...]) -> list[str]:
    """Bind each R0 proof view to the shared fail-closed rendering contract."""

    errors = audit_r0_shared_component()
    for path in _proof_vue_files(paths):
        text = path.read_text(encoding="utf-8")
        missing = _missing_terms(
            text,
            ("import R0ProofView", "R0ProofView.vue", "<R0ProofView", ':data-blocks="dataBlocks"'),
        )
        if missing:
            errors.append(f"{_display_path(path)} missing shared R0 proof binding: {', '.join(missing)}")
        if "const closedActions" in text and ':closed-actions="closedActions"' not in text:
            errors.append(
                f"{_display_path(path)} declares closedActions but does not bind them to R0ProofView"
            )
    return errors


def _existing_runtime_files() -> list[str]:
    return [_rel(path) for path in P23_RUNTIME_CANDIDATE_FILES if path.exists()]


def _existing_required_proof_files() -> list[str]:
    return [_rel(path) for path in P23_REQUIRED_PROOF_FILES if path.exists()]


def _audit_runtime_proof_files() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    required_terms = {
        ROOT / "app" / "observability" / "alert_rules.py": (
            "P23_ALERT_CONTRACT_VERSION",
            "MetricSample",
            "AlertRule",
            "no_telemetry",
            "REAL_NOTIFICATION_ALLOWED = False",
            "AUTOMATIC_ACTION_ALLOWED = False",
            "PRODUCTION_ALERT_SWITCH_ALLOWED = False",
        ),
        ROOT / "app" / "observability" / "alert_evaluator.py": (
            "evaluate_alert_rule",
            "dedup_grouping_key",
            "dry-run",
            "notification_sent=False",
            "automatic_action_allowed=AUTOMATIC_ACTION_ALLOWED",
        ),
        ROOT / "app" / "observability" / "incident_store.py": (
            "IncidentTimeline",
            "link_failed_span",
            "recovery_verification",
            "primary_interactions",
            "safe_deep_link_params",
        ),
        ROOT / "app" / "observability" / "notification_worker.py": (
            "DryRunNotificationWorker",
            "NotificationDlqEntry",
            "REAL_NOTIFICATION_ALLOWED = False",
            "notification_failure_entered_dlq",
            "self_loop_guard",
        ),
        ROOT / "app" / "persistence" / "alert_repo.py": (
            "InMemoryAlertRepository",
            "CursorCodec",
            "ListRequest",
            "assert_same_authority",
        ),
        ROOT / "app" / "persistence" / "incident_repo.py": (
            "InMemoryIncidentRepository",
            "CursorCodec",
            "ListRequest",
            "assert_same_authority",
        ),
        ROOT
        / "web"
        / "apps"
        / "web-antd"
        / "src"
        / "views"
        / "superagent"
        / "control-v2"
        / "views"
        / "project"
        / "observe"
        / "AlertsView.vue": (
            "productionSwitchAllowed = false",
            "realNotificationAllowed = false",
            "automaticActionAllowed = false",
            "observe.alerts.production_switch",
            "observe.alerts.real_notification",
            "observe.alerts.automatic_action",
        ),
        ROOT / "scripts" / "p23_alert_rule_eval.py": (
            "Read-only P23 dry-run Alert Rule evaluation helper",
            "does not create production",
            "evaluate_alert_rule",
        ),
        ROOT / "scripts" / "p23_notification_probe.py": (
            "Read-only P23 dry-run notification/DLQ helper",
            "never sends real notification",
            "DryRunNotificationWorker",
        ),
    }
    for path, terms in required_terms.items():
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        missing = [term for term in terms if term not in text]
        if missing:
            errors.append(f"{_rel(path)} missing P23 proof terms: {', '.join(missing)}")
        if "app.gateway.main" in text:
            errors.append(f"{_rel(path)} must not depend on app.gateway.main")
    errors.extend(audit_r0_vue_proof_files(P23_REQUIRED_PROOF_FILES))
    if len(_existing_required_proof_files()) != len(P23_REQUIRED_PROOF_FILES):
        warnings.append("P23 proof modules are not complete yet")
    return errors, warnings


def audit_static_safety(prometheus_text: str, gateway_text: str, control_api_text: str, automation_im_safety_text: str) -> dict[str, Any]:
    metrics_present = "build_metrics_text" in prometheus_text and "CONTENT_TYPE_LATEST" in prometheus_text
    doctor_present = "/v1/admin/doctor/status" in gateway_text and "findings" in gateway_text
    control_doctor_client_present = "getAdminDoctorStatus" in control_api_text
    alert_runtime_wired = any(
        term in (prometheus_text + "\n" + gateway_text + "\n" + control_api_text)
        for term in ("AlertRule", "Incident", "alert_evaluator", "control_v2_alerts")
    )
    notification_control_present = "notification_ref" in automation_im_safety_text
    return {
        "metrics_present": metrics_present,
        "doctor_present": doctor_present,
        "control_doctor_client_present": control_doctor_client_present,
        "notification_control_present": notification_control_present,
        "alert_runtime_wired": alert_runtime_wired,
        "static_safe": metrics_present and doctor_present and control_doctor_client_present,
    }


def audit_preflight_texts(
    p23_sprint_text: str,
    p23_adr_text: str,
    p21_report: dict[str, Any],
    p22_report: dict[str, Any],
    static_safety: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P23Blocker] = []
    combined_text = p23_sprint_text + "\n" + p23_adr_text

    if not _implementation_allowed(p21_report):
        blockers.append(
            P23Blocker(
                id="P21_READ_MODEL",
                status=str(_summary(p21_report).get("preflight_status", "unknown")),
                reason="P21 Read Model is not stable",
            )
        )
    if not _implementation_allowed(p22_report):
        blockers.append(
            P23Blocker(
                id="P22_TRACE_WORKBENCH",
                status=str(_summary(p22_report).get("preflight_status", "unknown")),
                reason="P22 Trace Workbench is not stable",
            )
        )
    for marker, blocker_id, reason in REQUIRED_APPROVAL_MARKERS:
        if not _approval_confirmed(combined_text, marker):
            blockers.append(P23Blocker(id=blocker_id, status="missing_signed_marker", reason=reason))

    for invalid_marker, message in (
        ("P23_REAL_NOTIFICATION_ENABLE_APPROVED", "P23 must not approve real notification enablement"),
        ("P23_AUTOMATIC_ROLLBACK_APPROVED", "P23 must not approve automatic rollback"),
        ("P23_HIGH_RISK_AUTO_REMEDIATION_APPROVED", "P23 must not approve high-risk auto remediation"),
    ):
        if _approval_confirmed(combined_text, invalid_marker):
            errors.append(message)

    if static_safety.get("alert_runtime_wired") and blockers:
        errors.append("P23 alert/incident runtime appears wired while prerequisites are missing")
    if not static_safety.get("static_safe"):
        errors.append("P23 static safety failed: existing metrics/doctor/control client evidence is missing")

    if blockers:
        if "P23 preflight blocked" not in p23_sprint_text:
            errors.append("P23 sprint doc must explicitly record P23 preflight blocked while prerequisites are missing")
        for stop_line in REQUIRED_STOP_LINES:
            if stop_line not in p23_sprint_text:
                errors.append(f"P23 sprint doc missing stop-line constraint: {stop_line}")
        missing_adr = _missing_terms(p23_adr_text, REQUIRED_ADR_TERMS)
        if missing_adr:
            errors.append(f"P23 ADR missing terms: {', '.join(missing_adr)}")
        missing_sprint = _missing_terms(p23_sprint_text, REQUIRED_SPRINT_TERMS)
        if missing_sprint:
            errors.append(f"P23 sprint doc missing terms: {', '.join(missing_sprint)}")
    else:
        warnings.append("P23 dependencies appear ready; real notification and automatic actions still require separate approvals")

    ready = not blockers and not errors
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": "ready_for_alert_incident_implementation" if ready else "blocked_preflight_only",
        "implementation_allowed": ready,
        "rule_evaluator_allowed": ready,
        "incident_runtime_allowed": ready,
        "real_notification_allowed": False,
        "automatic_action_allowed": False,
        "production_switch_allowed": False,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p23_sprint_text = _read_required(P23_SPRINT, errors)
    p23_adr_text = _read_required(P23_ADR, errors)
    prometheus_text = _read_required(PROMETHEUS, errors)
    gateway_text = _read_required(GATEWAY_MAIN, errors)
    control_api_text = _read_required(CONTROL_API, errors)
    automation_im_safety_text = _read_required(AUTOMATION_IM_SAFETY, errors)
    p21_report = p21.audit_repo()
    p22_report = p22.audit_repo()
    static_safety = audit_static_safety(prometheus_text, gateway_text, control_api_text, automation_im_safety_text)
    preflight = audit_preflight_texts(
        p23_sprint_text,
        p23_adr_text,
        p21_report,
        p22_report,
        static_safety,
    )
    errors.extend(preflight["errors"])
    runtime_files = _existing_runtime_files()
    if preflight["preflight_status"] != "ready_for_alert_incident_implementation" and runtime_files:
        errors.append("P23 alert/incident runtime files exist while prerequisites are missing: " + ", ".join(runtime_files))
    proof_errors, proof_warnings = _audit_runtime_proof_files()
    errors.extend(proof_errors)
    warnings = list(preflight["warnings"]) + proof_warnings
    proof_files = _existing_required_proof_files()
    implementation_status = "preflight_only"
    if preflight["implementation_allowed"] and len(proof_files) == len(P23_REQUIRED_PROOF_FILES):
        implementation_status = "core_modules_present"
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_status": implementation_status,
        "implementation_allowed": preflight["implementation_allowed"],
        "rule_evaluator_allowed": preflight["rule_evaluator_allowed"],
        "incident_runtime_allowed": preflight["incident_runtime_allowed"],
        "real_notification_allowed": preflight["real_notification_allowed"],
        "automatic_action_allowed": preflight["automatic_action_allowed"],
        "production_switch_allowed": preflight["production_switch_allowed"],
        "blocker_count": len(preflight["blockers"]),
        "runtime_file_count": len(runtime_files),
        "proof_file_count": len(proof_files),
        "required_proof_file_count": len(P23_REQUIRED_PROOF_FILES),
        "p21_preflight_status": _summary(p21_report).get("preflight_status"),
        "p22_preflight_status": _summary(p22_report).get("preflight_status"),
        "metrics_present": static_safety.get("metrics_present"),
        "doctor_present": static_safety.get("doctor_present"),
        "control_doctor_client_present": static_safety.get("control_doctor_client_present"),
        "notification_control_present": static_safety.get("notification_control_present"),
        "alert_runtime_wired": static_safety.get("alert_runtime_wired"),
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": warnings,
        "blockers": preflight["blockers"],
        "static_safety": static_safety,
        "runtime_files": runtime_files,
        "proof_files": proof_files,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P23 Alert/Incident preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P21/P22 and P23 approvals allow implementation",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P23 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P23 Alert/Incident implementation is not approved because prerequisites are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
