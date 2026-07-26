"""P31 legacy Control retirement / code deletion preflight gate.

This script is read-only. It prevents deletion of the legacy 17-view Control
monolith, legacy APIs/adapters, dual-read/write dependencies, fields or data
until P30 Enterprise-ready, the GA Action Matrix, migration evidence and the
90-day zero legacy-exclusive traffic report are all signed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import scripts.audit_p03_control_v2 as p03
import scripts.audit_p14_migration_cutover as p14
import scripts.audit_p15_stage1a_integration as p15
import scripts.audit_p16_workspace_portfolio as p16
import scripts.audit_p17_pilot as p17
import scripts.audit_p30_enterprise_rollout as p30


ROOT = Path(__file__).resolve().parents[1]
P31_REPORT = ROOT / "docs" / "security" / "superagent-control-plane-v2-p31-retirement-readiness-report-2026-07-12.md"
P31_SPRINT = ROOT / "docs" / "sprints" / "sprint-66-cpv2-p31-legacy-retirement-control-monolith.md"

CONTROL_DIR = ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control"
CONTROL_INDEX = CONTROL_DIR / "index.vue"
CHAT_DIR = ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "chat"
CHAT_INDEX = CHAT_DIR / "index.vue"
CHAT_PROJECT_PROFILE = CHAT_DIR / "useProjectProfile.ts"
CHAT_STREAM = CHAT_DIR / "useChatStream.ts"
ROUTES_CORE = ROOT / "web" / "apps" / "web-antd" / "src" / "router" / "routes" / "core.ts"
AGENT_WEB_CONFIG = ROOT / "web" / "apps" / "web-antd" / "src" / "config" / "agent-web.ts"
CONTROL_API = ROOT / "web" / "apps" / "web-antd" / "src" / "api" / "superagent" / "control.ts"
GATEWAY_MAIN = ROOT / "app" / "gateway" / "main.py"
PERSISTENCE_FACTORY = ROOT / "app" / "persistence" / "factory.py"
DUAL_WRITE_REPO = ROOT / "app" / "persistence" / "dual_write.py"
APPROVAL_REPO = ROOT / "app" / "persistence" / "approval_repo.py"

P31_RUNTIME_CANDIDATE_FILES = (
    ROOT / "scripts" / "p31_delete_legacy_control.py",
    ROOT / "scripts" / "p31_remove_legacy_routes.py",
    ROOT / "scripts" / "p31_delete_legacy_api.py",
    ROOT / "app" / "gateway" / "legacy_retirement.py",
    ROOT / "app" / "persistence" / "legacy_retirement_repo.py",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-retired",
)

REQUIRED_APPROVAL_MARKERS = (
    (
        "P31_RETIREMENT_READINESS_REPORT_APPROVED",
        "P31_RETIREMENT_READINESS_REPORT",
        "Retirement Readiness Report is not approved",
    ),
    (
        "P31_90_DAY_ZERO_LEGACY_TRAFFIC_APPROVED",
        "P31_90_DAY_ZERO_LEGACY_TRAFFIC",
        "90-day zero legacy API exclusive traffic report is not approved",
    ),
    (
        "P31_CLIENT_BOOKMARK_SDK_MIGRATION_APPROVED",
        "P31_CLIENT_BOOKMARK_SDK_MIGRATION",
        "client, bookmark, SDK and documentation migration is not approved",
    ),
    (
        "P31_ADAPTER_DUALWRITE_EXIT_APPROVED",
        "P31_ADAPTER_DUALWRITE_EXIT",
        "adapter and dual-read/write exit is not approved",
    ),
    (
        "P31_SCOPE_RECONCILIATION_CHECKPOINT_APPROVED",
        "P31_SCOPE_RECONCILIATION_CHECKPOINT",
        "last scoped reconciliation and checkpoint are not approved",
    ),
    (
        "P31_CHAT_EXCLUSION_AND_DEP_SCAN_APPROVED",
        "P31_CHAT_EXCLUSION_AND_DEP_SCAN",
        "Chat exclusion and route/import/storage/bundle dependency scan are not approved",
    ),
    (
        "P31_ROLLBACK_ARTIFACT_APPROVED",
        "P31_ROLLBACK_ARTIFACT",
        "read-only rollback artifact and rollback window are not approved",
    ),
    (
        "P31_SUPPORT_NOTICE_APPROVED",
        "P31_SUPPORT_NOTICE",
        "support announcement, on-call and escalation updates are not approved",
    ),
    (
        "P31_DELETE_PR_SEQUENCE_APPROVED",
        "P31_DELETE_PR_SEQUENCE",
        "small-PR retirement sequence is not approved",
    ),
    (
        "P31_RETENTION_LEGAL_HOLD_DATA_DELETE_POLICY_APPROVED",
        "P31_RETENTION_LEGAL_HOLD_DATA_DELETE_POLICY",
        "retention/legal-hold policy for any old data deletion is not approved",
    ),
)

INVALID_APPROVAL_MARKERS = (
    ("P31_LEGACY_CONTROL_DELETE_APPROVED", "P31 must not approve legacy Control deletion before readiness evidence is signed"),
    ("P31_LEGACY_API_DELETE_APPROVED", "P31 must not approve legacy API deletion before readiness evidence is signed"),
    ("P31_ADAPTER_DELETE_APPROVED", "P31 must not approve adapter deletion before exit evidence is signed"),
    ("P31_LEGACY_DATA_DELETE_APPROVED", "P31 must not approve old data deletion through code retirement"),
    ("P31_CHAT_DELETE_APPROVED", "P31 must not approve Chat deletion"),
    ("P31_SKIP_90_DAY_TRAFFIC_APPROVED", "P31 must not skip the 90-day zero legacy-exclusive traffic evidence"),
    ("P31_REOPEN_LEGACY_UNSAFE_WRITE_APPROVED", "P31 rollback must not reopen known unsafe legacy writes"),
)

REQUIRED_STOP_LINES = (
    "Do not delete code, route, field, data or adapter while P30, 90-day traffic and migration evidence are missing.",
    "Do not delete Chat, Chat SSE client, Abort/finish idempotency or project/profile storage.",
    "Do not silently redirect unknown legacy query to a guessed project.",
    "Do not remove legacy API/adapter/feature flag/field in the same version without approved compatibility.",
    "Do not delete Control monolith until route/import/storage/bundle scan is 0.",
    "Do not treat mock, synthetic or incomplete 90-day evidence as production observation.",
    "Do not delete old data through code retirement; retention/legal hold and independent approval are required.",
    "Do not re-open old unsafe write paths as rollback.",
    "Do not remove audit, incident, dashboard, runbook or failure history.",
    "Do not start P31 deletion PR sequence without owner sign-off and rollback artifact.",
)

REQUIRED_REPORT_TERMS = (
    "Retirement Readiness Report",
    "90-day traffic",
    "legacy API exclusive traffic",
    "client/bookmark",
    "adapter/dual-read/write",
    "data/permission diff",
    "support ticket",
    "Chat/shared imports",
    "rollback artifact",
    "owner sign-off",
    "warning/redirect",
    "stop new write",
    "stop read dependency",
    "remove adapter/API",
    "delete monolith",
    "versioned redirect/deprecation",
    "canonical",
    "unknown legacy query",
    "typed explanation",
    "scope reconciliation",
    "checkpoint",
    "Approval",
    "Usage",
    "Registry",
    "Telemetry",
    "OpenAPI",
    "SDK",
    "deprecation",
    "expand/contract",
    "web/apps/web-antd/src/views/superagent/control/index.vue",
    "composables",
    "styles",
    "fixtures",
    "route/import/storage/bundle scan",
    "web/apps/web-antd/src/views/superagent/chat/",
    "Chat SSE client",
    "Abort/finish idempotency",
    "project storage",
    "Chat stream project/profile/environment",
    "legacy storage migration",
    "console",
    "axe",
    "visual",
    "performance",
    "deploy",
    "restore",
    "failure drill",
    "Requirement mapping",
    "retention/legal hold",
    "audit history",
    "GA conclusion",
)

REQUIRED_SPRINT_TERMS = (
    "P31 preflight blocked",
    "P30 Enterprise Rollout",
    "Enterprise-ready",
    "GA Action Matrix",
    "90-day legacy exclusive traffic",
    "migration/permission diff",
    "SDK/docs migration",
    "rollback window",
    "support announcement",
    "current deprecation/observation/dependency scan only",
    "Chat out of scope",
    "do not delete",
    "legacy control monolith present",
    "adapter/dual-read/write dependency present",
    "route/import/storage dependency scan",
    "not CPv2 Legacy Retirement authority",
    "P31 deletion not admitted",
)


@dataclass(frozen=True)
class P31Blocker:
    id: str
    status: str
    reason: str


def _rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _summary(report: dict[str, Any]) -> dict[str, Any]:
    summary = report.get("summary", {})
    return summary if isinstance(summary, dict) else {}


def _implementation_allowed(report: dict[str, Any]) -> bool:
    return bool(_summary(report).get("implementation_allowed"))


def _read_optional(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def _read_required(path: Path, errors: list[str]) -> str:
    if not path.exists():
        errors.append(f"missing required artifact: {_rel(path)}")
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def _approval_confirmed(text: str, marker: str) -> bool:
    return re.search(rf"(?m)^APPROVAL_CONFIRMED::{re.escape(marker)}\s+owner=", text) is not None


def _missing_terms(text: str, terms: tuple[str, ...]) -> list[str]:
    return [term for term in terms if term not in text]


def _existing_runtime_files() -> list[str]:
    return [_rel(path) for path in P31_RUNTIME_CANDIDATE_FILES if path.exists()]


def _count_files(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(1 for item in path.rglob("*") if item.is_file())


def audit_static_safety() -> dict[str, Any]:
    routes_text = _read_optional(ROUTES_CORE)
    agent_web_text = _read_optional(AGENT_WEB_CONFIG)
    control_api_text = _read_optional(CONTROL_API)
    gateway_text = _read_optional(GATEWAY_MAIN)
    factory_text = _read_optional(PERSISTENCE_FACTORY)
    dual_write_text = _read_optional(DUAL_WRITE_REPO)
    approval_text = _read_optional(APPROVAL_REPO)
    chat_index_text = _read_optional(CHAT_INDEX)
    chat_stream_text = _read_optional(CHAT_STREAM)
    chat_profile_text = _read_optional(CHAT_PROJECT_PROFILE)

    combined_route_text = "\n".join((routes_text, agent_web_text, control_api_text, gateway_text))
    combined_adapter_text = "\n".join((gateway_text, approval_text, factory_text, dual_write_text))

    legacy_control_monolith_present = CONTROL_INDEX.exists()
    legacy_control_file_count = _count_files(CONTROL_DIR)
    chat_dir_present = CHAT_DIR.exists() and CHAT_INDEX.exists()
    chat_project_profile_present = CHAT_PROJECT_PROFILE.exists() and "useProjectProfile" in chat_index_text + chat_profile_text
    chat_stream_present = CHAT_STREAM.exists() and "useChatStream" in chat_index_text + chat_stream_text
    chat_abort_finish_present = "AbortController" in chat_stream_text and "finish" in chat_stream_text
    legacy_route_static_present = "/superagent/control" in combined_route_text
    dual_write_static_present = "dual_write" in combined_adapter_text or "DualWrite" in combined_adapter_text
    adapter_static_present = "adapter" in combined_adapter_text.lower() or "legacy" in combined_adapter_text.lower()
    deletion_runtime_wired = any(
        term in combined_route_text + "\n" + combined_adapter_text
        for term in (
            "/v2/legacy-retirement",
            "p31_delete",
            "legacy_control_deleted",
            "LegacyRetirement",
            "control_monolith_delete",
            "deleteLegacyControl",
        )
    )

    static_safe = all(
        (
            legacy_control_monolith_present,
            legacy_control_file_count > 0,
            chat_dir_present,
            chat_project_profile_present,
            chat_stream_present,
            chat_abort_finish_present,
            legacy_route_static_present,
            dual_write_static_present,
            adapter_static_present,
        )
    )
    return {
        "legacy_control_monolith_present": legacy_control_monolith_present,
        "legacy_control_file_count": legacy_control_file_count,
        "chat_dir_present": chat_dir_present,
        "chat_project_profile_present": chat_project_profile_present,
        "chat_stream_present": chat_stream_present,
        "chat_abort_finish_present": chat_abort_finish_present,
        "legacy_route_static_present": legacy_route_static_present,
        "dual_write_static_present": dual_write_static_present,
        "adapter_static_present": adapter_static_present,
        "deletion_runtime_wired": deletion_runtime_wired,
        "static_safe": static_safe,
    }


def audit_preflight_texts(
    p31_report_text: str,
    p31_sprint_text: str,
    dependency_reports: dict[str, dict[str, Any]],
    static_safety: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P31Blocker] = []
    combined_text = p31_report_text + "\n" + p31_sprint_text
    p30_summary = _summary(dependency_reports["p30"])

    dependency_blockers = (
        ("P14_MIGRATION_CUTOVER", "P14 migration/cutover is not complete", "p14"),
        ("P15_CONTRACT_MIGRATION", "P15 contract/migration Gate is not complete", "p15"),
        ("P16_WORKSPACE_PORTFOLIO", "P16 Portfolio/Project Shell build is not complete", "p16"),
        ("P17_PILOT", "P17 biao Pilot is not complete", "p17"),
        ("P30_ENTERPRISE_ROLLOUT", "P30 Enterprise Rollout is not complete", "p30"),
    )
    for blocker_id, reason, key in dependency_blockers:
        if not _implementation_allowed(dependency_reports[key]):
            blockers.append(
                P31Blocker(
                    id=blocker_id,
                    status=str(_summary(dependency_reports[key]).get("preflight_status", "unknown")),
                    reason=reason,
                )
            )

    if p30_summary.get("enterprise_ready_signoff_allowed") is not True:
        blockers.append(
            P31Blocker(
                id="P30_ENTERPRISE_READY_SIGNOFF",
                status=str(p30_summary.get("preflight_status", "unknown")),
                reason="P30 Enterprise-ready final signoff is not available",
            )
        )
    if p30_summary.get("ga_action_matrix_freeze_allowed") is not True:
        blockers.append(
            P31Blocker(
                id="P30_GA_ACTION_MATRIX",
                status=str(p30_summary.get("preflight_status", "unknown")),
                reason="P30 GA Action Matrix is not frozen/signed",
            )
        )
    if p30_summary.get("ga_timer_start_allowed") is not True:
        blockers.append(
            P31Blocker(
                id="P30_90_DAY_ZERO_LEGACY_TRAFFIC",
                status=str(p30_summary.get("preflight_status", "unknown")),
                reason="90-day zero legacy API exclusive traffic evidence is not started or complete",
            )
        )
    if p30_summary.get("p31_removal_allowed") is not True:
        blockers.append(
            P31Blocker(
                id="P30_P31_REMOVAL_INPUT",
                status=str(p30_summary.get("preflight_status", "unknown")),
                reason="P30 has not approved the P31 removal input package",
            )
        )

    for marker, blocker_id, reason in REQUIRED_APPROVAL_MARKERS:
        if not _approval_confirmed(combined_text, marker):
            blockers.append(P31Blocker(id=blocker_id, status="missing_signed_marker", reason=reason))

    for invalid_marker, message in INVALID_APPROVAL_MARKERS:
        if _approval_confirmed(combined_text, invalid_marker):
            errors.append(message)

    if not bool(_summary(dependency_reports["p03"]).get("ok")):
        errors.append("P03 Control v2 baseline is not available for safe legacy retirement comparison")
    if not static_safety.get("static_safe"):
        errors.append("P31 static safety failed: legacy Control, Chat, route, adapter or dual-write evidence is missing")
    if not static_safety.get("legacy_control_monolith_present") and blockers:
        errors.append("legacy Control monolith disappeared while P31 deletion is not admitted")
    if not static_safety.get("chat_dir_present"):
        errors.append("Chat directory is missing; P31 must not delete Chat")
    if static_safety.get("deletion_runtime_wired") and blockers:
        errors.append("P31 deletion/retirement runtime appears wired while prerequisites are missing")

    if blockers:
        if "P31 preflight blocked" not in p31_sprint_text:
            errors.append("P31 sprint doc must explicitly record P31 preflight blocked while prerequisites are missing")
        for stop_line in REQUIRED_STOP_LINES:
            if stop_line not in p31_sprint_text:
                errors.append(f"P31 sprint doc missing stop-line constraint: {stop_line}")
        missing_report = _missing_terms(p31_report_text, REQUIRED_REPORT_TERMS)
        if missing_report:
            errors.append(f"P31 retirement report missing terms: {', '.join(missing_report)}")
        missing_sprint = _missing_terms(p31_sprint_text, REQUIRED_SPRINT_TERMS)
        if missing_sprint:
            errors.append(f"P31 sprint doc missing terms: {', '.join(missing_sprint)}")
    else:
        warnings.append("P31 dependencies appear ready; deletion still requires staged small PR execution and rollback artifact verification")

    ready = not blockers and not errors
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": "ready_for_retirement_sequence" if ready else "blocked_preflight_only",
        "implementation_allowed": ready,
        "retirement_report_allowed": ready,
        "deprecation_observation_allowed": True,
        "dependency_scan_allowed": True,
        "warning_redirect_allowed": ready,
        "stop_new_write_allowed": ready,
        "stop_read_dependency_allowed": ready,
        "legacy_api_adapter_removal_allowed": ready,
        "control_monolith_delete_allowed": ready,
        "legacy_field_delete_allowed": ready,
        "legacy_data_delete_allowed": False,
        "chat_deletion_allowed": False,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p31_report_text = _read_required(P31_REPORT, errors)
    p31_sprint_text = _read_required(P31_SPRINT, errors)

    dependency_reports = {
        "p03": p03.audit_repo(ROOT),
        "p14": p14.audit_repo(),
        "p15": p15.audit_repo(),
        "p16": p16.audit_repo(),
        "p17": p17.audit_repo(),
        "p30": p30.audit_repo(),
    }
    static_safety = audit_static_safety()
    preflight = audit_preflight_texts(p31_report_text, p31_sprint_text, dependency_reports, static_safety)
    errors.extend(preflight["errors"])
    runtime_files = _existing_runtime_files()
    if preflight["preflight_status"] != "ready_for_retirement_sequence" and runtime_files:
        errors.append("P31 legacy retirement runtime files exist while prerequisites are missing: " + ", ".join(runtime_files))

    p30_summary = _summary(dependency_reports["p30"])
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_allowed": preflight["implementation_allowed"],
        "retirement_report_allowed": preflight["retirement_report_allowed"],
        "deprecation_observation_allowed": preflight["deprecation_observation_allowed"],
        "dependency_scan_allowed": preflight["dependency_scan_allowed"],
        "warning_redirect_allowed": preflight["warning_redirect_allowed"],
        "stop_new_write_allowed": preflight["stop_new_write_allowed"],
        "stop_read_dependency_allowed": preflight["stop_read_dependency_allowed"],
        "legacy_api_adapter_removal_allowed": preflight["legacy_api_adapter_removal_allowed"],
        "control_monolith_delete_allowed": preflight["control_monolith_delete_allowed"],
        "legacy_field_delete_allowed": preflight["legacy_field_delete_allowed"],
        "legacy_data_delete_allowed": preflight["legacy_data_delete_allowed"],
        "chat_deletion_allowed": preflight["chat_deletion_allowed"],
        "blocker_count": len(preflight["blockers"]),
        "runtime_file_count": len(runtime_files),
        "p03_ok": _summary(dependency_reports["p03"]).get("ok"),
        "p14_preflight_status": _summary(dependency_reports["p14"]).get("preflight_status"),
        "p15_preflight_status": _summary(dependency_reports["p15"]).get("preflight_status"),
        "p16_preflight_status": _summary(dependency_reports["p16"]).get("preflight_status"),
        "p17_preflight_status": _summary(dependency_reports["p17"]).get("preflight_status"),
        "p30_preflight_status": p30_summary.get("preflight_status"),
        "p30_enterprise_ready_signoff_allowed": p30_summary.get("enterprise_ready_signoff_allowed"),
        "p30_ga_action_matrix_freeze_allowed": p30_summary.get("ga_action_matrix_freeze_allowed"),
        "p30_ga_timer_start_allowed": p30_summary.get("ga_timer_start_allowed"),
        "p30_legacy_deletion_allowed": p30_summary.get("legacy_deletion_allowed"),
        "p30_p31_removal_allowed": p30_summary.get("p31_removal_allowed"),
        "legacy_control_monolith_present": static_safety.get("legacy_control_monolith_present"),
        "legacy_control_file_count": static_safety.get("legacy_control_file_count"),
        "chat_dir_present": static_safety.get("chat_dir_present"),
        "chat_project_profile_present": static_safety.get("chat_project_profile_present"),
        "chat_stream_present": static_safety.get("chat_stream_present"),
        "chat_abort_finish_present": static_safety.get("chat_abort_finish_present"),
        "legacy_route_static_present": static_safety.get("legacy_route_static_present"),
        "dual_write_static_present": static_safety.get("dual_write_static_present"),
        "adapter_static_present": static_safety.get("adapter_static_present"),
        "deletion_runtime_wired": static_safety.get("deletion_runtime_wired"),
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": preflight["warnings"],
        "blockers": preflight["blockers"],
        "static_safety": static_safety,
        "runtime_files": runtime_files,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P31 legacy Control retirement preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P30/90-day/migration evidence allows the retirement sequence",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P31 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P31 legacy retirement/deletion is not approved because prerequisites are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
