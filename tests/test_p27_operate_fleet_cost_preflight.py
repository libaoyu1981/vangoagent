from __future__ import annotations

import scripts.audit_p27_operate_fleet_cost as p27


def _ready_report(status: str = "ready_for_implementation") -> dict[str, object]:
    return {"summary": {"implementation_allowed": True, "preflight_status": status, "ok": True}}


def _blocked_report(status: str) -> dict[str, object]:
    return {"summary": {"implementation_allowed": False, "preflight_status": status, "ok": True}}


def _static_safety(ok: bool = True, *, runtime_wired: bool = False) -> dict[str, object]:
    return {
        "legacy_usage_get_present": ok,
        "permission_catalog_present": ok,
        "control_api_present": ok,
        "project_route_static_present": True,
        "operate_frontend_shell_present": True,
        "backend_runtime_or_enablement_wired": runtime_wired,
        "operate_runtime_wired": runtime_wired,
        "static_safe": ok,
    }


def _dependency_reports(ready: bool = False) -> dict[str, dict[str, object]]:
    base = {
        "p25": _blocked_report("blocked_preflight_only"),
        "p26": _blocked_report("blocked_preflight_only"),
    }
    if ready:
        base.update({key: _ready_report(f"{key}_ready") for key in ("p10", "p16", "p20", "p21", "p22", "p23")})
        return base
    base.update(
        {
            "p10": _blocked_report("blocked_missing_approval"),
            "p16": _blocked_report("blocked_missing_stage1a_or_registry"),
            "p20": _blocked_report("blocked_preflight_only"),
            "p21": _blocked_report("blocked_preflight_only"),
            "p22": _blocked_report("blocked_preflight_only"),
            "p23": _blocked_report("blocked_preflight_only"),
        }
    )
    return base


def _complete_blocked_text() -> tuple[str, str]:
    sprint = """
P27 preflight blocked
Do not create or wire `/v2/platform`, OperateShell route or platform aggregation runtime while prerequisites are blocked.
Do not enable cross-tenant Operate access.
Do not allow tenant operate to cross tenant boundary.
Do not allow project users to see platform totals, global assets or other project details.
Do not let platform aggregates flow back into project pages.
Do not use partial/stale/no telemetry/missing attribution as 0 or green.
Do not mark Cost/Quota/showback as authoritative before P20 authority switch is approved.
Do not reveal private provider ID, SecretRef, internal endpoint, private dataset/document/index ID or high-cardinality sensitive labels.
Do not open R3/R4 platform actions without P12 operation and Per-action Gate.
Do not make one global flag unlock Operate Overview, Fleet/Assets and Alerts/Cost/Quota together.
P10 platform capability/roles
P16 Portfolio
P20 Usage/cost/read authority
P21 Read Model
P22 Trace drilldown
P23 Alert/Incident
Release summary state is `unsupported/no_telemetry`
OperateShell/Overview
Fleet/Assets
Alerts/Cost/Quota
project page platform totals=0
private asset ID redaction
Cost/Quota uses P20 Usage authority
non-authoritative
fleet -> project -> agent -> trace
R3/R4 writes remain forbidden or unsupported
not CPv2 Platform Operate authority
"""
    adr = """
/v2/platform
platform capability
Tenant Operate
tenant-scoped
cross tenant boundary
Project users
cross-project visibility
scope_level
window
as_of
coverage
watermark
source
data classification
platform totals
global MCP
global backup
global retention
health
SLO
cost
alerts
risk
partial
stale
no_telemetry
data minimization
Agent
Endpoint
Model
Tool
MCP
Skill
Knowledge
Memory
Automation
IM
owner
environment_mode
binding
version
status
classification
dependency
last-used
allowed_actions
history
Private provider IDs
SecretRef
internal endpoints
private dataset/document/index IDs
P23 Alert/Incident
second membership authorization
P20 Usage authority
price version
non-authoritative
currency
exchange date
showback
fleet -> project -> agent -> trace
R0/R1 read-only
R3/R4 platform actions
OperateShell
independent routes/chunks/flags
cursor/virtualization
"""
    return sprint, adr


def test_p27_preflight_is_ready_and_core_modules_are_present_after_signed_inputs() -> None:
    report = p27.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_operate_fleet_cost_implementation"
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["operate_overview_allowed"] is True
    assert report["summary"]["fleet_assets_allowed"] is True
    assert report["summary"]["alerts_cost_quota_allowed"] is True
    assert report["summary"]["platform_route_allowed"] is False
    assert report["summary"]["cross_tenant_operate_allowed"] is False
    assert report["summary"]["cost_quota_authoritative"] is False
    assert report["summary"]["r3_r4_platform_actions_allowed"] is False
    assert report["summary"]["runtime_file_count"] == len(p27.P27_RUNTIME_CANDIDATE_FILES)
    assert report["summary"]["proof_file_count"] == len(p27.P27_REQUIRED_PROOF_FILES)
    assert report["summary"]["required_proof_file_count"] == len(p27.P27_REQUIRED_PROOF_FILES)
    assert report["summary"]["p10_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p16_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p20_preflight_status"] == "ready_for_rollup_backup_preparation"
    assert report["summary"]["p21_preflight_status"] == "ready_for_overview_read_model_implementation"
    assert report["summary"]["p22_preflight_status"] == "ready_for_trace_query_implementation"
    assert report["summary"]["p23_preflight_status"] == "ready_for_alert_incident_implementation"
    assert report["summary"]["release_summary_state"] == "available_additive"
    assert report["summary"]["legacy_usage_get_present"] is True
    assert report["summary"]["permission_catalog_present"] is True
    assert report["summary"]["control_api_present"] is True
    assert report["summary"]["operate_frontend_shell_present"] is True
    assert report["summary"]["backend_runtime_or_enablement_wired"] is False
    assert report["summary"]["operate_runtime_wired"] is False
    assert report["blockers"] == []


def test_p27_text_accepts_ready_dependencies_and_signed_markers() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P27_PLATFORM_OPERATE_SCOPE_ROLE_APPROVED owner=Security/Product/Architecture
APPROVAL_CONFIRMED::P27_CROSS_PROJECT_DATA_CLASSIFICATION_APPROVED owner=Security/Data/Compliance
APPROVAL_CONFIRMED::P27_OPERATE_API_CONTRACT_APPROVED owner=Backend/Frontend/Product
APPROVAL_CONFIRMED::P27_FLEET_ASSETS_VISIBILITY_APPROVED owner=Security/Product/SRE
APPROVAL_CONFIRMED::P27_ALERT_COST_QUOTA_POLICY_APPROVED owner=SRE/Data/Finance
APPROVAL_CONFIRMED::P27_FRONTEND_ROUTE_FLAG_MATRIX_APPROVED owner=Frontend/Product/QA
APPROVAL_CONFIRMED::P27_PERFORMANCE_COST_BUDGET_APPROVED owner=SRE/Data/QA
"""

    result = p27.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _dependency_reports(ready=True),
        _static_safety(),
    )

    assert result["preflight_status"] == "ready_for_operate_fleet_cost_implementation"
    assert result["implementation_allowed"] is True
    assert result["operate_overview_allowed"] is True
    assert result["fleet_assets_allowed"] is True
    assert result["alerts_cost_quota_allowed"] is True
    assert result["platform_route_allowed"] is False
    assert result["cross_tenant_operate_allowed"] is False
    assert result["cost_quota_authoritative"] is False
    assert result["r3_r4_platform_actions_allowed"] is False
    assert result["blockers"] == []


def test_p27_invalid_platform_route_authority_and_r3_markers_are_not_allowed() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P27_PLATFORM_OPERATE_SCOPE_ROLE_APPROVED owner=Security/Product/Architecture
APPROVAL_CONFIRMED::P27_CROSS_PROJECT_DATA_CLASSIFICATION_APPROVED owner=Security/Data/Compliance
APPROVAL_CONFIRMED::P27_OPERATE_API_CONTRACT_APPROVED owner=Backend/Frontend/Product
APPROVAL_CONFIRMED::P27_FLEET_ASSETS_VISIBILITY_APPROVED owner=Security/Product/SRE
APPROVAL_CONFIRMED::P27_ALERT_COST_QUOTA_POLICY_APPROVED owner=SRE/Data/Finance
APPROVAL_CONFIRMED::P27_FRONTEND_ROUTE_FLAG_MATRIX_APPROVED owner=Frontend/Product/QA
APPROVAL_CONFIRMED::P27_PERFORMANCE_COST_BUDGET_APPROVED owner=SRE/Data/QA
APPROVAL_CONFIRMED::P27_PLATFORM_ROUTE_ENABLE_APPROVED owner=SRE/Product
APPROVAL_CONFIRMED::P27_CROSS_TENANT_OPERATE_APPROVED owner=Security/Product
APPROVAL_CONFIRMED::P27_COST_QUOTA_AUTHORITY_APPROVED owner=Data/Finance
APPROVAL_CONFIRMED::P27_R3_R4_PLATFORM_ACTIONS_APPROVED owner=SRE/Security
"""

    result = p27.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _dependency_reports(ready=True),
        _static_safety(),
    )

    assert result["platform_route_allowed"] is False
    assert result["cross_tenant_operate_allowed"] is False
    assert result["cost_quota_authoritative"] is False
    assert result["r3_r4_platform_actions_allowed"] is False
    assert any("platform route" in error for error in result["errors"])
    assert any("cross-tenant Operate" in error for error in result["errors"])
    assert any("Cost/Quota authority" in error for error in result["errors"])
    assert any("R3/R4 platform actions" in error for error in result["errors"])


def test_p27_preflight_requires_terms_when_dependencies_missing() -> None:
    result = p27.audit_preflight_texts(
        "placeholder",
        "placeholder",
        _dependency_reports(),
        _static_safety(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert any("P27 preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
    assert any("ADR missing terms" in error for error in result["errors"])
    assert any("sprint doc missing terms" in error for error in result["errors"])


def test_p27_static_safety_failure_blocks_check() -> None:
    result = p27.audit_preflight_texts(
        *_complete_blocked_text(),
        _dependency_reports(),
        _static_safety(ok=False),
    )

    assert any("P27 static safety failed" in error for error in result["errors"])


def test_p27_runtime_wired_while_blocked_is_error() -> None:
    result = p27.audit_preflight_texts(
        *_complete_blocked_text(),
        _dependency_reports(),
        _static_safety(runtime_wired=True),
    )

    assert any("P27 Operate runtime appears wired" in error for error in result["errors"])


def test_p27_blocked_docs_are_sufficient_for_consistent_fail_closed_state() -> None:
    result = p27.audit_preflight_texts(
        *_complete_blocked_text(),
        _dependency_reports(),
        _static_safety(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert result["errors"] == []
