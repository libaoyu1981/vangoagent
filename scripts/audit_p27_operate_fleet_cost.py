"""P27 Platform Operate/Fleet/Cost preflight gate.

This script is read-only. It prevents platform operate routes, cross-project
aggregation, Fleet runtime, platform Alerts, Cost/Quota authority and platform
write actions before P10/P16/P20-P23 and P27 approvals are ready.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import scripts.audit_p10_identity_scope_authz as p10
import scripts.audit_p16_workspace_portfolio as p16
import scripts.audit_p20_rollup_retention_backup as p20
import scripts.audit_p21_overview_read_model as p21
import scripts.audit_p22_trace_query_workbench as p22
import scripts.audit_p23_alert_incident as p23
import scripts.audit_p25_release_traffic as p25
import scripts.audit_p26_canary_effect_recovery as p26


ROOT = Path(__file__).resolve().parents[1]
P27_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p27-operate-fleet-cost-adr-2026-07-12.md"
P27_SPRINT = ROOT / "docs" / "sprints" / "sprint-62-cpv2-p27-operate-fleet-cost-showback.md"
GATEWAY_MAIN = ROOT / "app" / "gateway" / "main.py"
PERMISSION_CATALOG = ROOT / "app" / "gateway" / "permission_catalog.py"
CONTROL_API = ROOT / "web" / "apps" / "web-antd" / "src" / "api" / "superagent" / "control.ts"
ROUTES_CORE = ROOT / "web" / "apps" / "web-antd" / "src" / "router" / "routes" / "core.ts"

P27_RUNTIME_CANDIDATE_FILES = (
    ROOT / "app" / "operate",
    ROOT / "app" / "gateway" / "operate.py",
    ROOT / "app" / "persistence" / "operate_read_model_repo.py",
    ROOT / "app" / "persistence" / "fleet_inventory_repo.py",
    ROOT / "app" / "persistence" / "showback_repo.py",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "operate",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "views" / "operate" / "OperateShell.vue",
    ROOT / "web" / "apps" / "web-antd" / "src" / "api" / "superagent" / "operate.ts",
    ROOT / "scripts" / "p27_operate_aggregate.py",
    ROOT / "scripts" / "p27_fleet_inventory_probe.py",
)
P27_REQUIRED_PROOF_FILES = P27_RUNTIME_CANDIDATE_FILES

REQUIRED_APPROVAL_MARKERS = (
    (
        "P27_PLATFORM_OPERATE_SCOPE_ROLE_APPROVED",
        "P27_PLATFORM_OPERATE_SCOPE_ROLE",
        "platform/tenant operate scope and role policy is not approved",
    ),
    (
        "P27_CROSS_PROJECT_DATA_CLASSIFICATION_APPROVED",
        "P27_CROSS_PROJECT_DATA_CLASSIFICATION",
        "cross-project aggregation data classification is not approved",
    ),
    (
        "P27_OPERATE_API_CONTRACT_APPROVED",
        "P27_OPERATE_API_CONTRACT",
        "Operate API contract is not approved",
    ),
    (
        "P27_FLEET_ASSETS_VISIBILITY_APPROVED",
        "P27_FLEET_ASSETS_VISIBILITY",
        "Fleet/Assets visibility policy is not approved",
    ),
    (
        "P27_ALERT_COST_QUOTA_POLICY_APPROVED",
        "P27_ALERT_COST_QUOTA_POLICY",
        "Alert/Cost/Quota policy is not approved",
    ),
    (
        "P27_FRONTEND_ROUTE_FLAG_MATRIX_APPROVED",
        "P27_FRONTEND_ROUTE_FLAG_MATRIX",
        "frontend route/flag matrix is not approved",
    ),
    (
        "P27_PERFORMANCE_COST_BUDGET_APPROVED",
        "P27_PERFORMANCE_COST_BUDGET",
        "performance/cost budget is not approved",
    ),
)

REQUIRED_STOP_LINES = (
    "Do not create or wire `/v2/platform`, OperateShell route or platform aggregation runtime while prerequisites are blocked.",
    "Do not enable cross-tenant Operate access.",
    "Do not allow tenant operate to cross tenant boundary.",
    "Do not allow project users to see platform totals, global assets or other project details.",
    "Do not let platform aggregates flow back into project pages.",
    "Do not use partial/stale/no telemetry/missing attribution as 0 or green.",
    "Do not mark Cost/Quota/showback as authoritative before P20 authority switch is approved.",
    "Do not reveal private provider ID, SecretRef, internal endpoint, private dataset/document/index ID or high-cardinality sensitive labels.",
    "Do not open R3/R4 platform actions without P12 operation and Per-action Gate.",
    "Do not make one global flag unlock Operate Overview, Fleet/Assets and Alerts/Cost/Quota together.",
)
REQUIRED_ADR_TERMS = (
    "/v2/platform",
    "platform capability",
    "Tenant Operate",
    "tenant-scoped",
    "cross tenant boundary",
    "Project users",
    "cross-project visibility",
    "scope_level",
    "window",
    "as_of",
    "coverage",
    "watermark",
    "source",
    "data classification",
    "platform totals",
    "global MCP",
    "global backup",
    "global retention",
    "health",
    "SLO",
    "cost",
    "alerts",
    "risk",
    "partial",
    "stale",
    "no_telemetry",
    "data minimization",
    "Agent",
    "Endpoint",
    "Model",
    "Tool",
    "MCP",
    "Skill",
    "Knowledge",
    "Memory",
    "Automation",
    "IM",
    "owner",
    "environment_mode",
    "binding",
    "version",
    "status",
    "classification",
    "dependency",
    "last-used",
    "allowed_actions",
    "history",
    "Private provider IDs",
    "SecretRef",
    "internal endpoints",
    "private dataset/document/index IDs",
    "P23 Alert/Incident",
    "second membership authorization",
    "P20 Usage authority",
    "price version",
    "non-authoritative",
    "currency",
    "exchange date",
    "showback",
    "fleet -> project -> agent -> trace",
    "R0/R1 read-only",
    "R3/R4 platform actions",
    "OperateShell",
    "independent routes/chunks/flags",
    "cursor/virtualization",
)
REQUIRED_SPRINT_TERMS = (
    "P27 preflight blocked",
    "P10 platform capability/roles",
    "P16 Portfolio",
    "P20 Usage/cost/read authority",
    "P21 Read Model",
    "P22 Trace drilldown",
    "P23 Alert/Incident",
    "Release summary state is `unsupported/no_telemetry`",
    "OperateShell/Overview",
    "Fleet/Assets",
    "Alerts/Cost/Quota",
    "project page platform totals=0",
    "private asset ID redaction",
    "Cost/Quota uses P20 Usage authority",
    "non-authoritative",
    "fleet -> project -> agent -> trace",
    "R3/R4 writes remain forbidden or unsupported",
    "not CPv2 Platform Operate authority",
)


@dataclass(frozen=True)
class P27Blocker:
    id: str
    status: str
    reason: str


def _rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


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


def _existing_runtime_files() -> list[str]:
    return [_rel(path) for path in P27_RUNTIME_CANDIDATE_FILES if path.exists()]


def _iter_text_files(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    if not path.exists():
        return []
    return [item for item in path.rglob("*") if item.is_file() and item.suffix in {".py", ".vue", ".ts"}]


def _read_optional(path: Path) -> str:
    if not path.exists():
        return ""
    if path.is_dir():
        return "\n".join(item.read_text(encoding="utf-8") for item in _iter_text_files(path))
    return path.read_text(encoding="utf-8")


def _existing_required_proof_files() -> list[str]:
    return [_rel(path) for path in P27_REQUIRED_PROOF_FILES if path.exists()]


def audit_runtime_proof_files() -> dict[str, Any]:
    errors: list[str] = []
    missing_files = [_rel(path) for path in P27_REQUIRED_PROOF_FILES if not path.exists()]
    if missing_files:
        errors.append("P27 proof files missing: " + ", ".join(missing_files))

    checks: tuple[tuple[Path, tuple[str, ...]], ...] = (
        (
            ROOT / "app" / "operate",
            (
                "OperateScope",
                "PLATFORM_ROUTE_ALLOWED = False",
                "CROSS_TENANT_OPERATE_ALLOWED = False",
                "COST_QUOTA_AUTHORITATIVE = False",
                "R3_R4_PLATFORM_ACTIONS_ALLOWED = False",
                "project page platform totals=0",
                "private asset ID redaction",
                "non-authoritative",
                "fleet -> project -> agent -> trace",
            ),
        ),
        (
            ROOT / "app" / "gateway" / "operate.py",
            ("OperateProofService", "platform_route_allowed", "cross_tenant_operate_allowed", "r3_r4_platform_actions_allowed"),
        ),
        (
            ROOT / "app" / "persistence" / "operate_read_model_repo.py",
            ("InMemoryOperateReadModelRepository", "OperateOverview"),
        ),
        (
            ROOT / "app" / "persistence" / "fleet_inventory_repo.py",
            ("InMemoryFleetInventoryRepository", "FleetInventory"),
        ),
        (
            ROOT / "app" / "persistence" / "showback_repo.py",
            ("InMemoryShowbackRepository", "ShowbackRecord"),
        ),
        (
            ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "operate",
            (
                "no_telemetry",
                "control-v2-operate-overview",
                "control-v2-operate-fleet",
                "control-v2-operate-cost",
                "operate.cost.authority_switch",
            ),
        ),
        (
            ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "views" / "operate" / "OperateShell.vue",
            ("control-v2-operate-shell", "RouteErrorBoundary", "RouterView", "operateView"),
        ),
        (
            ROOT / "web" / "apps" / "web-antd" / "src" / "api" / "superagent" / "operate.ts",
            ("platformRouteAllowed = false", "crossTenantOperateAllowed = false", "costQuotaAuthoritative = false", "r3r4PlatformActionsAllowed = false"),
        ),
        (
            ROOT / "scripts" / "p27_operate_aggregate.py",
            ("build_operate_proof", "project page platform totals=0", "cost_quota_authoritative", "fleet"),
        ),
        (
            ROOT / "scripts" / "p27_fleet_inventory_probe.py",
            ("build_fleet_probe", "private asset ID redaction", "SecretRef_redacted", "internal_endpoint_redacted"),
        ),
    )
    for path, terms in checks:
        text = _read_optional(path)
        missing = _missing_terms(text, terms)
        if missing:
            errors.append(f"P27 proof file {_rel(path)} missing terms: {', '.join(missing)}")

    errors.extend(p23.audit_r0_vue_proof_files(P27_REQUIRED_PROOF_FILES))
    proof_text = "\n".join(_read_optional(path) for path in P27_REQUIRED_PROOF_FILES)
    shared_gate_text = _read_optional(
        ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "components" / "R0ProofView.vue"
    )
    shared_gate_missing = _missing_terms(shared_gate_text, ("CapabilityGate", 'state="unsupported"'))
    if shared_gate_missing:
        errors.append("P27 shared R0 proof gate missing terms: " + ", ".join(shared_gate_missing))
    if ':closed-actions="closedActions"' not in proof_text:
        errors.append("P27 operate views must bind closedActions into the shared fail-closed proof view")
    forbidden_terms = (
        "PLATFORM_ROUTE_ALLOWED = True",
        "CROSS_TENANT_OPERATE_ALLOWED = True",
        "COST_QUOTA_AUTHORITATIVE = True",
        "R3_R4_PLATFORM_ACTIONS_ALLOWED = True",
        "platformRouteAllowed = true",
        "crossTenantOperateAllowed = true",
        "costQuotaAuthoritative = true",
        "r3r4PlatformActionsAllowed = true",
        "platform_route_allowed\": True",
        "cross_tenant_operate_allowed\": True",
        "cost_quota_authoritative\": True",
        "r3_r4_platform_actions_allowed\": True",
    )
    for term in forbidden_terms:
        if term in proof_text:
            errors.append(f"P27 proof contains forbidden enablement term: {term}")

    return {
        "errors": errors,
        "proof_files": _existing_required_proof_files(),
        "proof_file_count": len(_existing_required_proof_files()),
        "required_proof_file_count": len(P27_REQUIRED_PROOF_FILES),
    }


def audit_static_safety(gateway_text: str, permission_text: str, control_api_text: str, routes_text: str) -> dict[str, Any]:
    legacy_usage_get_present = "/v1/admin/usage" in gateway_text and "async def admin_usage" in gateway_text
    permission_catalog_present = "Capability" in permission_text or "permissions" in permission_text.lower()
    control_api_present = "getAdminUsage" in control_api_text or "usage" in control_api_text.lower()
    operate_frontend_shell_present = (
        "buildControlV2OperateRoutes" in routes_text
        and "isControlV2OperateEnabled()" in routes_text
    )
    backend_runtime_or_enablement_wired = any(
        term in (gateway_text + "\n" + control_api_text)
        for term in (
            "/v2/platform",
            "control_v2_operate",
            "FleetAssets",
            "PlatformAlerts",
            "Showback",
        )
    )
    project_route_static_present = "superagent" in routes_text.lower()
    return {
        "legacy_usage_get_present": legacy_usage_get_present,
        "permission_catalog_present": permission_catalog_present,
        "control_api_present": control_api_present,
        "project_route_static_present": project_route_static_present,
        "operate_frontend_shell_present": operate_frontend_shell_present,
        "backend_runtime_or_enablement_wired": backend_runtime_or_enablement_wired,
        # Backward-compatible summary key: runtime now means backend/enablement,
        # not the default-off R0 frontend shell.
        "operate_runtime_wired": backend_runtime_or_enablement_wired,
        "static_safe": legacy_usage_get_present and permission_catalog_present and control_api_present,
    }


def audit_preflight_texts(
    p27_sprint_text: str,
    p27_adr_text: str,
    dependency_reports: dict[str, dict[str, Any]],
    static_safety: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P27Blocker] = []
    combined_text = p27_sprint_text + "\n" + p27_adr_text

    dependency_blockers = (
        ("P10_PLATFORM_CAPABILITY", "P10 platform capability/roles are not stable", "p10"),
        ("P16_PORTFOLIO", "P16 Portfolio is not stable", "p16"),
        ("P20_USAGE_COST_AUTHORITY", "P20 Usage/cost authority is not stable", "p20"),
        ("P21_READ_MODEL", "P21 Read Model is not stable", "p21"),
        ("P22_TRACE_DRILLDOWN", "P22 Trace drilldown is not stable", "p22"),
        ("P23_ALERT_INCIDENT", "P23 Alert/Incident chain is not stable", "p23"),
    )
    for blocker_id, reason, key in dependency_blockers:
        report = dependency_reports[key]
        if not _implementation_allowed(report):
            blockers.append(
                P27Blocker(
                    id=blocker_id,
                    status=str(_summary(report).get("preflight_status", "unknown")),
                    reason=reason,
                )
            )

    for marker, blocker_id, reason in REQUIRED_APPROVAL_MARKERS:
        if not _approval_confirmed(combined_text, marker):
            blockers.append(P27Blocker(id=blocker_id, status="missing_signed_marker", reason=reason))

    for invalid_marker, message in (
        ("P27_PLATFORM_ROUTE_ENABLE_APPROVED", "P27 must not approve platform route enablement"),
        ("P27_CROSS_TENANT_OPERATE_APPROVED", "P27 must not approve cross-tenant Operate access"),
        ("P27_COST_QUOTA_AUTHORITY_APPROVED", "P27 must not approve Cost/Quota authority"),
        ("P27_R3_R4_PLATFORM_ACTIONS_APPROVED", "P27 must not approve R3/R4 platform actions"),
    ):
        if _approval_confirmed(combined_text, invalid_marker):
            errors.append(message)

    if static_safety.get("operate_runtime_wired") and blockers:
        errors.append("P27 Operate runtime appears wired while prerequisites are missing")
    if not static_safety.get("static_safe"):
        errors.append("P27 static safety failed: legacy usage/permission/control evidence is missing")

    if blockers:
        if "P27 preflight blocked" not in p27_sprint_text:
            errors.append("P27 sprint doc must explicitly record P27 preflight blocked while prerequisites are missing")
        for stop_line in REQUIRED_STOP_LINES:
            if stop_line not in p27_sprint_text:
                errors.append(f"P27 sprint doc missing stop-line constraint: {stop_line}")
        missing_adr = _missing_terms(p27_adr_text, REQUIRED_ADR_TERMS)
        if missing_adr:
            errors.append(f"P27 ADR missing terms: {', '.join(missing_adr)}")
        missing_sprint = _missing_terms(p27_sprint_text, REQUIRED_SPRINT_TERMS)
        if missing_sprint:
            errors.append(f"P27 sprint doc missing terms: {', '.join(missing_sprint)}")
    else:
        warnings.append("P27 dependencies appear ready; platform route, cost authority and R3/R4 actions still require separate approvals")

    ready = not blockers and not errors
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": "ready_for_operate_fleet_cost_implementation" if ready else "blocked_preflight_only",
        "implementation_allowed": ready,
        "operate_overview_allowed": ready,
        "fleet_assets_allowed": ready,
        "alerts_cost_quota_allowed": ready,
        "platform_route_allowed": False,
        "cross_tenant_operate_allowed": False,
        "cost_quota_authoritative": False,
        "r3_r4_platform_actions_allowed": False,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p27_sprint_text = _read_required(P27_SPRINT, errors)
    p27_adr_text = _read_required(P27_ADR, errors)
    gateway_text = _read_required(GATEWAY_MAIN, errors)
    permission_text = _read_required(PERMISSION_CATALOG, errors)
    control_api_text = _read_required(CONTROL_API, errors)
    routes_text = _read_required(ROUTES_CORE, errors)
    dependency_reports = {
        "p10": p10.audit_repo(),
        "p16": p16.audit_repo(),
        "p20": p20.audit_repo(),
        "p21": p21.audit_repo(),
        "p22": p22.audit_repo(),
        "p23": p23.audit_repo(),
        "p25": p25.audit_repo(),
        "p26": p26.audit_repo(),
    }
    static_safety = audit_static_safety(gateway_text, permission_text, control_api_text, routes_text)
    preflight = audit_preflight_texts(p27_sprint_text, p27_adr_text, dependency_reports, static_safety)
    runtime_proof = audit_runtime_proof_files()
    errors.extend(preflight["errors"])
    runtime_files = _existing_runtime_files()
    if preflight["preflight_status"] != "ready_for_operate_fleet_cost_implementation" and runtime_files:
        errors.append("P27 Operate/Fleet/Cost runtime files exist while prerequisites are missing: " + ", ".join(runtime_files))
    if preflight["preflight_status"] == "ready_for_operate_fleet_cost_implementation":
        errors.extend(runtime_proof["errors"])
    p25_summary = _summary(dependency_reports["p25"])
    p26_summary = _summary(dependency_reports["p26"])
    release_summary_state = "available_additive" if p25_summary.get("implementation_allowed") and p26_summary.get("implementation_allowed") else "unsupported/no_telemetry"
    implementation_status = preflight["preflight_status"]
    if preflight["preflight_status"] == "ready_for_operate_fleet_cost_implementation" and not runtime_proof["errors"]:
        implementation_status = "core_modules_present"
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_status": implementation_status,
        "implementation_allowed": preflight["implementation_allowed"],
        "operate_overview_allowed": preflight["operate_overview_allowed"],
        "fleet_assets_allowed": preflight["fleet_assets_allowed"],
        "alerts_cost_quota_allowed": preflight["alerts_cost_quota_allowed"],
        "platform_route_allowed": preflight["platform_route_allowed"],
        "cross_tenant_operate_allowed": preflight["cross_tenant_operate_allowed"],
        "cost_quota_authoritative": preflight["cost_quota_authoritative"],
        "r3_r4_platform_actions_allowed": preflight["r3_r4_platform_actions_allowed"],
        "blocker_count": len(preflight["blockers"]),
        "runtime_file_count": len(runtime_files),
        "p10_preflight_status": _summary(dependency_reports["p10"]).get("preflight_status"),
        "p16_preflight_status": _summary(dependency_reports["p16"]).get("preflight_status"),
        "p20_preflight_status": _summary(dependency_reports["p20"]).get("preflight_status"),
        "p21_preflight_status": _summary(dependency_reports["p21"]).get("preflight_status"),
        "p22_preflight_status": _summary(dependency_reports["p22"]).get("preflight_status"),
        "p23_preflight_status": _summary(dependency_reports["p23"]).get("preflight_status"),
        "p25_preflight_status": p25_summary.get("preflight_status"),
        "p26_preflight_status": p26_summary.get("preflight_status"),
        "release_summary_state": release_summary_state,
        "legacy_usage_get_present": static_safety.get("legacy_usage_get_present"),
        "permission_catalog_present": static_safety.get("permission_catalog_present"),
        "control_api_present": static_safety.get("control_api_present"),
        "project_route_static_present": static_safety.get("project_route_static_present"),
        "operate_frontend_shell_present": static_safety.get("operate_frontend_shell_present"),
        "backend_runtime_or_enablement_wired": static_safety.get(
            "backend_runtime_or_enablement_wired"
        ),
        "operate_runtime_wired": static_safety.get("operate_runtime_wired"),
        "proof_file_count": runtime_proof["proof_file_count"],
        "required_proof_file_count": runtime_proof["required_proof_file_count"],
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": preflight["warnings"],
        "blockers": preflight["blockers"],
        "static_safety": static_safety,
        "runtime_files": runtime_files,
        "proof_files": runtime_proof["proof_files"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P27 Operate/Fleet/Cost preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P10/P16/P20-P23 and P27 approvals allow implementation",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P27 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P27 Operate/Fleet/Cost implementation is not approved because prerequisites are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
