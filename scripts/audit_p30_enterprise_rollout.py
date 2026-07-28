"""P30 Enterprise rollout / GA readiness preflight gate.

This script is read-only. It prevents Enterprise-ready claims, GA cohort
expansion, 90-day legacy-exclusive traffic timer start and legacy removal before
P08/P17/P22-P29, P02 production exposure, P15 contract/migration and P30 rollout
approvals are complete.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import scripts.audit_p02_stage0n_acceptance as p02
import scripts.audit_p08_stage0_gates as p08
import scripts.audit_p15_stage1a_integration as p15
import scripts.audit_p17_pilot as p17
import scripts.audit_p22_trace_query_workbench as p22
import scripts.audit_p23_alert_incident as p23
import scripts.audit_p24_evaluation_models as p24
import scripts.audit_p25_release_traffic as p25
import scripts.audit_p26_canary_effect_recovery as p26
import scripts.audit_p27_operate_fleet_cost as p27
import scripts.audit_p28_admin_compliance_audit as p28
import scripts.audit_p29_resilience_ha_dr as p29


ROOT = Path(__file__).resolve().parents[1]
P30_PLAN = ROOT / "docs" / "security" / "superagent-control-plane-v2-p30-enterprise-rollout-plan-2026-07-12.md"
P30_SPRINT = ROOT / "docs" / "sprints" / "sprint-65-cpv2-p30-enterprise-rollout-ga-readiness.md"
P00_ACTION_INVENTORY = ROOT / "docs" / "security" / "superagent-control-plane-v2-p00-action-inventory-2026-07-11.md"
P08_SPRINT = ROOT / "docs" / "sprints" / "sprint-43-cpv2-p08-stage0-gates-and-support-scope.md"
P17_SPRINT = ROOT / "docs" / "sprints" / "sprint-52-cpv2-p17-biao-readonly-pilot.md"
OPENAPI_STAGE1A = ROOT / "docs" / "openapi" / "superagent-control-plane-v2-stage1a.yaml"
GATEWAY_MAIN = ROOT / "app" / "gateway" / "main.py"
CONTROL_API = ROOT / "web" / "apps" / "web-antd" / "src" / "api" / "superagent" / "control.ts"
ROUTES_CORE = ROOT / "web" / "apps" / "web-antd" / "src" / "router" / "routes" / "core.ts"

P30_RUNTIME_CANDIDATE_FILES = (
    ROOT / "app" / "enterprise_rollout",
    ROOT / "app" / "gateway" / "enterprise_rollout.py",
    ROOT / "app" / "persistence" / "rollout_cohort_repo.py",
    ROOT / "app" / "persistence" / "legacy_traffic_repo.py",
    ROOT / "app" / "persistence" / "ga_action_matrix_repo.py",
    ROOT / "scripts" / "p30_start_ga_timer.py",
    ROOT / "scripts" / "p30_legacy_traffic_report.py",
    ROOT / "scripts" / "p30_expand_cohort.py",
    ROOT
    / "web"
    / "apps"
    / "web-antd"
    / "src"
    / "views"
    / "superagent"
    / "control-v2"
    / "views"
    / "operate"
    / "rollout",
)
P30_REQUIRED_PROOF_FILES = P30_RUNTIME_CANDIDATE_FILES

REQUIRED_APPROVAL_MARKERS = (
    (
        "P30_ENTERPRISE_ROLLOUT_PLAN_APPROVED",
        "P30_ENTERPRISE_ROLLOUT_PLAN",
        "Enterprise Rollout Plan is not approved",
    ),
    (
        "P30_COHORT_SEQUENCE_APPROVED",
        "P30_COHORT_SEQUENCE",
        "cohort sequence and observation windows are not approved",
    ),
    (
        "P30_GA_ACTION_SUPPORT_MATRIX_APPROVED",
        "P30_GA_ACTION_SUPPORT_MATRIX",
        "GA Action Support Matrix is not approved",
    ),
    (
        "P30_MULTITENANT_REPRESENTATIVE_VALIDATION_APPROVED",
        "P30_MULTITENANT_REPRESENTATIVE_VALIDATION",
        "representative multi-tenant/project validation is not approved",
    ),
    (
        "P30_ENTERPRISE_READY_SIGNOFF_APPROVED",
        "P30_ENTERPRISE_READY_SIGNOFF",
        "Enterprise-ready signoff is not approved",
    ),
    (
        "P30_LEGACY_TRAFFIC_OBSERVABILITY_APPROVED",
        "P30_LEGACY_TRAFFIC_OBSERVABILITY",
        "legacy traffic observability is not approved",
    ),
    (
        "P30_90_DAY_RULE_APPROVED",
        "P30_90_DAY_RULE",
        "90-day legacy-exclusive traffic rule is not approved",
    ),
    (
        "P30_MIGRATION_COMMUNICATION_SUPPORT_APPROVED",
        "P30_MIGRATION_COMMUNICATION_SUPPORT",
        "migration, communication, support and escalation plan is not approved",
    ),
    (
        "P30_DATA_COST_BUDGET_APPROVED",
        "P30_DATA_COST_BUDGET",
        "data/cost budget for rollout observation is not approved",
    ),
    (
        "P30_P31_INPUT_APPROVED",
        "P30_P31_INPUT",
        "P31 legacy removal input package is not approved",
    ),
)

INVALID_APPROVAL_MARKERS = (
    ("P30_LEGACY_ROUTE_DELETE_APPROVED", "P30 must not approve deletion of legacy route/API/code/data"),
    ("P30_GA_TIMER_STARTED_APPROVED", "P30 must not start the 90-day timer from preflight evidence"),
    ("P30_UNSUPPORTED_ACTION_MARKED_GA_APPROVED", "P30 must not mark unsupported/fail-closed actions as GA supported"),
    ("P30_SKIP_MULTITENANT_VALIDATION_APPROVED", "P30 must not skip representative multi-tenant validation"),
    ("P30_IGNORE_LEGACY_EXCLUSIVE_TRAFFIC_APPROVED", "P30 must not ignore unapproved legacy-exclusive traffic"),
)

P30_R1_APPROVAL_MARKERS = (
    (
        "P30_R1_BIAO_PRODUCTION_OBSERVATION_APPROVED",
        ("project=biao", "scope=readonly", "no_ga=true", "no_write=true"),
    ),
    (
        "P30_R1_FLAG_ENABLEMENT_PLAN_APPROVED",
        ("flag=control_v2_enabled", "project=biao", "default_off=true", "live_flag_enabled=false"),
    ),
    (
        "P30_R1_DASHBOARD_QUERY_OWNER_APPROVED",
        ("owner=libaoyu",),
    ),
    (
        "P30_R1_ONCALL_APPROVED",
        ("primary=libaoyu", "security=libaoyu", "sre=libaoyu", "product=libaoyu"),
    ),
    (
        "P30_R1_STOP_THRESHOLDS_APPROVED",
        ("owner=libaoyu",),
    ),
    (
        "P30_R1_ROLLBACK_WINDOW_APPROVED",
        ("owner=libaoyu", "max_rollback_time=30m"),
    ),
)

REQUIRED_STOP_LINES = (
    "Do not expand cohort, enable GA cohort, start Enterprise-ready, start 90-day timer or delete legacy while prerequisites are blocked.",
    "Do not mark fail-closed, unsupported or temporary adapter actions as GA supported.",
    "Do not use single-tenant production traffic as multi-tenant proof.",
    "Do not use mock, synthetic-only or single click evidence as production observation.",
    "Do not start legacy exclusive traffic 90-day clock with observation gaps or telemetry integrity failure.",
    "Do not delete legacy route/API/code/data in P30.",
    "Do not reopen unsafe writes through legacy migration or fallback.",
    "Do not average away per tenant/project/role/environment/region failures.",
    "Do not collect prompt/content/body/PII in rollout or legacy traffic telemetry.",
    "Do not claim Enterprise-ready while any Critical/High Threat, HA/DR scope, GA action or rollback ability is unresolved.",
)

REQUIRED_PLAN_TERMS = (
    "Enterprise Rollout Plan",
    "cohort sequence",
    "internal operator",
    "biao",
    "second project",
    "more projects/tenants",
    "GA cohort",
    "representative tenant/project/role/environment/region",
    "observation window",
    "success threshold",
    "stop threshold",
    "rollback threshold",
    "data/cost budget",
    "communication/on-call",
    "approval owner",
    "Global invariant",
    "Per-action Gate",
    "Pilot-ready",
    "Enterprise-ready",
    "GA Action Support Matrix",
    "supported",
    "formally cut",
    "OpenAPI",
    "SDK",
    "UI",
    "permissions",
    "docs",
    "Critical/High Threat",
    "cross scope",
    "redaction/reveal",
    "operation/effect",
    "network",
    "telemetry/read model",
    "performance/cost",
    "HA/DR",
    "RUM",
    "API",
    "queue",
    "storage",
    "coverage",
    "alert",
    "incident",
    "eval",
    "release",
    "cost",
    "DR",
    "sample",
    "automatic stop",
    "legacy redirect",
    "compatibility adapter",
    "dual-read/write",
    "legacy API exclusive traffic",
    "subject/client/version/tenant/project",
    "no sensitive body",
    "dashboard/query/owner",
    "90 consecutive days",
    "timezone",
    "start point",
    "planned exception",
    "reset",
    "telemetry integrity failure",
    "synthetic/redirect probe",
    "P31",
    "rollback artifact",
)

REQUIRED_SPRINT_TERMS = (
    "P30 preflight blocked",
    "P08 four-layer Gate",
    "P17 Pilot",
    "P22-P28",
    "P29 HA/DR Gate",
    "P02 production exposure",
    "P15 contract/migration",
    "data protection/retention/on-call",
    "current cohort/read-only",
    "no GA timer",
    "no legacy deletion",
    "single-tenant production",
    "isolated multi-tenant validation",
    "GA Action Support Matrix",
    "legacy exclusive traffic",
    "90-day rule",
    "Enterprise-ready blocked",
    "not CPv2 Enterprise Rollout authority",
)


@dataclass(frozen=True)
class P30Blocker:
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


def _approval_line(text: str, marker: str) -> str:
    match = re.search(rf"(?m)^APPROVAL_CONFIRMED::{re.escape(marker)}\s+(.+)$", text)
    return match.group(1) if match else ""


def _approval_has_terms(text: str, marker: str, terms: tuple[str, ...]) -> bool:
    line = _approval_line(text, marker)
    return bool(line) and all(term in line for term in terms)


def _missing_terms(text: str, terms: tuple[str, ...]) -> list[str]:
    return [term for term in terms if term not in text]


def _existing_runtime_files() -> list[str]:
    return [_rel(path) for path in P30_RUNTIME_CANDIDATE_FILES if path.exists()]


def _iter_text_files(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    if not path.exists():
        return []
    return [item for item in path.rglob("*") if item.is_file() and item.suffix in {".py", ".vue", ".md", ".yml", ".yaml"}]


def _read_optional(path: Path) -> str:
    if not path.exists():
        return ""
    if path.is_dir():
        return "\n".join(item.read_text(encoding="utf-8") for item in _iter_text_files(path))
    return path.read_text(encoding="utf-8")


def _existing_required_proof_files() -> list[str]:
    return [_rel(path) for path in P30_REQUIRED_PROOF_FILES if path.exists()]


def audit_runtime_proof_files() -> dict[str, Any]:
    errors: list[str] = []
    missing_files = [_rel(path) for path in P30_REQUIRED_PROOF_FILES if not path.exists()]
    if missing_files:
        errors.append("P30 proof files missing: " + ", ".join(missing_files))

    checks: tuple[tuple[Path, tuple[str, ...]], ...] = (
        (
            ROOT / "app" / "enterprise_rollout",
            (
                "Enterprise Rollout Plan",
                "cohort sequence",
                "internal operator",
                "biao",
                "second project",
                "more projects/tenants",
                "GA cohort",
                "representative tenant/project/role/environment/region",
                "observation window",
                "success threshold",
                "stop threshold",
                "rollback threshold",
                "data/cost budget",
                "communication/on-call",
                "approval owner",
                "GA Action Support Matrix",
                "supported",
                "formally cut",
                "OpenAPI/SDK/UI/permissions/docs",
                "legacy API exclusive traffic",
                "subject/client/version/tenant/project",
                "no sensitive body",
                "dashboard/query/owner",
                "90 consecutive days",
                "timezone",
                "start point",
                "planned exception",
                "reset",
                "telemetry integrity failure",
                "synthetic/redirect probe",
                "rollback artifact",
                "ENTERPRISE_READY_CLAIM_ALLOWED = False",
                "COHORT_EXPANSION_ALLOWED = False",
                "GA_TIMER_START_ALLOWED = False",
                "LEGACY_DELETION_ALLOWED = False",
                "P31_REMOVAL_ALLOWED = False",
                "COLLECT_SENSITIVE_BODY_ALLOWED = False",
                "CONTROLLED_BIAO_PRODUCTION_OBSERVATION_ALLOWED = True",
                "LIVE_FLAG_ENABLED = False",
                "P30-R1 biao production observation",
                "ready_for_controlled_enablement",
                "Control v2 Project Portfolio / Project Shell / compatibility summary read-only",
                "minimum sample",
                "dashboard/query/owner",
                "on-call",
                "response SLA",
                "rollback window",
            ),
        ),
        (
            ROOT / "app" / "gateway" / "enterprise_rollout.py",
            (
                "EnterpriseRolloutProofService",
                "P08_ENTERPRISE_GATE",
                "Enterprise-ready blocked",
                "not GA",
                "no sensitive body",
                "ga_timer_start_allowed",
                "legacy_deletion_allowed",
                "controlled_biao_production_observation_allowed",
                "live_flag_enabled",
            ),
        ),
        (
            ROOT / "app" / "persistence" / "rollout_cohort_repo.py",
            ("InMemoryRolloutCohortRepository", "p30_r0_must_not_enable_cohort"),
        ),
        (
            ROOT / "app" / "persistence" / "legacy_traffic_repo.py",
            (
                "InMemoryLegacyTrafficRepository",
                "metadata-only legacy traffic",
                "p30_r0_must_not_start_90_day_timer",
            ),
        ),
        (
            ROOT / "app" / "persistence" / "ga_action_matrix_repo.py",
            ("InMemoryGaActionMatrixRepository", "supported/formally-cut action matrix rows only"),
        ),
        (
            ROOT / "scripts" / "p30_start_ga_timer.py",
            (
                "build_ga_timer_proof",
                "90 consecutive days",
                "timer_started",
                "ga_timer_start_allowed",
                "not started",
            ),
        ),
        (
            ROOT / "scripts" / "p30_legacy_traffic_report.py",
            (
                "build_legacy_traffic_report",
                "legacy redirect",
                "compatibility adapter",
                "legacy API exclusive traffic",
                "subject/client/version/tenant/project",
                "no sensitive body",
                "dashboard/query/owner",
            ),
        ),
        (
            ROOT / "scripts" / "p30_expand_cohort.py",
            (
                "build_cohort_expansion_proof",
                "cohort sequence",
                "isolated multi-tenant validation",
                "automatic stop",
                "Enterprise-ready blocked",
                "no GA timer",
                "no legacy deletion",
                "P30-R1 biao production observation",
                "controlled_biao_production_observation_allowed",
                "live_flag_enabled",
            ),
        ),
        (
            ROOT
            / "web"
            / "apps"
            / "web-antd"
            / "src"
            / "views"
            / "superagent"
            / "control-v2"
            / "views"
            / "operate"
            / "rollout",
            (
                "operate.rollout.cohort_expansion",
                "operate.rollout.ga_timer_start",
                "operate.rollout.legacy_deletion",
                "control-v2-operate-rollout",
            ),
        ),
    )
    for path, terms in checks:
        text = _read_optional(path)
        missing = _missing_terms(text, terms)
        if missing:
            errors.append(f"P30 proof file {_rel(path)} missing terms: {', '.join(missing)}")

    errors.extend(p23.audit_r0_vue_proof_files(P30_REQUIRED_PROOF_FILES))
    proof_text = "\n".join(_read_optional(path) for path in P30_REQUIRED_PROOF_FILES)
    shared_gate_text = _read_optional(
        ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "components" / "R0ProofView.vue"
    )
    shared_gate_missing = _missing_terms(shared_gate_text, ("CapabilityGate", 'state="unsupported"'))
    if shared_gate_missing:
        errors.append("P30 shared R0 proof gate missing terms: " + ", ".join(shared_gate_missing))
    if ':closed-actions="closedActions"' not in proof_text:
        errors.append("P30 rollout view must bind closedActions into the shared fail-closed proof view")
    forbidden_terms = (
        "ENTERPRISE_READY_CLAIM_ALLOWED = True",
        "COHORT_EXPANSION_ALLOWED = True",
        "GA_TIMER_START_ALLOWED = True",
        "LEGACY_DELETION_ALLOWED = True",
        "P31_REMOVAL_ALLOWED = True",
        "UNSUPPORTED_ACTION_MARKED_GA_ALLOWED = True",
        "SKIP_MULTITENANT_VALIDATION_ALLOWED = True",
        "IGNORE_LEGACY_EXCLUSIVE_TRAFFIC_ALLOWED = True",
        "COLLECT_SENSITIVE_BODY_ALLOWED = True",
        "LIVE_FLAG_ENABLED = True",
        "enterpriseReadyClaimAllowed = true",
        "cohortExpansionAllowed = true",
        "gaTimerStartAllowed = true",
        "legacyDeletionAllowed = true",
        "timer_started=True",
        "timer_started = True",
        "enabled=True",
        "enabled = True",
        "live_flag_enabled=True",
        "live_flag_enabled = True",
    )
    for term in forbidden_terms:
        if term in proof_text:
            errors.append(f"P30 proof contains forbidden enablement term: {term}")

    return {
        "errors": errors,
        "proof_files": _existing_required_proof_files(),
        "proof_file_count": len(_existing_required_proof_files()),
        "required_proof_file_count": len(P30_REQUIRED_PROOF_FILES),
    }


def _p02_stage_b_ready(report: dict[str, Any]) -> bool:
    return bool(_summary(report).get("stage_b_ready"))


def _p02_status(report: dict[str, Any]) -> str:
    summary = _summary(report)
    if summary.get("stage_b_ready"):
        return "stage_b_ready"
    if summary.get("static_artifacts_ok"):
        return "stage_b_not_ready"
    return "static_artifacts_failed"


def _p08_enterprise_ready(report: dict[str, Any]) -> bool:
    return _summary(report).get("enterprise_ready") == "ready"


def audit_static_safety(
    p00_text: str,
    p08_text: str,
    p17_text: str,
    openapi_text: str,
    gateway_text: str,
    control_api_text: str,
    routes_text: str,
) -> dict[str, Any]:
    p00_action_inventory_present = "HTTP routes | 141" in p00_text and "独立 machine-code actions | 151" in p00_text
    p08_gate_model_present = all(term in p08_text for term in ("Global", "Per-action", "Pilot-ready", "Enterprise-ready"))
    p17_cohort_plan_present = "control_v2_enabled" in p17_text and "cohort" in p17_text and "shadow diff" in p17_text
    openapi_sdk_contract_present = "openapi:" in openapi_text and "paths:" in openapi_text
    legacy_route_static_present = "/superagent/control" in routes_text or "/superagent/control" in control_api_text or "legacy" in gateway_text
    rollout_runtime_wired = any(
        term in gateway_text + "\n" + control_api_text + "\n" + routes_text
        for term in (
            "/v2/enterprise-rollout",
            "control_v2_ga",
            "legacy_exclusive_traffic",
            "ga_timer_started",
            "EnterpriseRollout",
            "GaActionMatrix",
        )
    )
    return {
        "p00_action_inventory_present": p00_action_inventory_present,
        "p08_gate_model_present": p08_gate_model_present,
        "p17_cohort_plan_present": p17_cohort_plan_present,
        "openapi_sdk_contract_present": openapi_sdk_contract_present,
        "legacy_route_static_present": legacy_route_static_present,
        "rollout_runtime_wired": rollout_runtime_wired,
        "static_safe": all(
            (
                p00_action_inventory_present,
                p08_gate_model_present,
                p17_cohort_plan_present,
                openapi_sdk_contract_present,
                legacy_route_static_present,
            )
        ),
    }


def audit_preflight_texts(
    p30_sprint_text: str,
    p30_plan_text: str,
    dependency_reports: dict[str, dict[str, Any]],
    static_safety: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P30Blocker] = []
    combined_text = p30_sprint_text + "\n" + p30_plan_text
    proof_only_enterprise_ready = _approval_has_terms(
        combined_text,
        "P30_ENTERPRISE_READY_SIGNOFF_APPROVED",
        ("scope=proof-only", "enterprise_ready=false"),
    )
    proof_only_timer_not_started = _approval_has_terms(
        combined_text,
        "P30_90_DAY_RULE_APPROVED",
        ("timer_start=false",),
    )
    proof_only_no_legacy_delete = _approval_has_terms(
        combined_text,
        "P30_P31_INPUT_APPROVED",
        ("scope=readiness-input-proof-only", "no_legacy_delete=true"),
    )
    proof_only_requested = proof_only_enterprise_ready and proof_only_timer_not_started and proof_only_no_legacy_delete
    p30_r1_marker_results = {
        marker: _approval_has_terms(combined_text, marker, terms)
        for marker, terms in P30_R1_APPROVAL_MARKERS
    }
    p30_r1_biao_observation_requested = all(p30_r1_marker_results.values())

    if not _p02_stage_b_ready(dependency_reports["p02"]):
        blockers.append(
            P30Blocker(
                id="P02_PRODUCTION_EXPOSURE",
                status=_p02_status(dependency_reports["p02"]),
                reason="P02 production exposure/network boundary is not approved",
            )
        )
    if not _p08_enterprise_ready(dependency_reports["p08"]):
        blockers.append(
            P30Blocker(
                id="P08_ENTERPRISE_GATE",
                status=str(_summary(dependency_reports["p08"]).get("enterprise_ready", "unknown")),
                reason="P08 Enterprise-ready four-layer Gate is not passed",
            )
        )
        if proof_only_requested:
            warnings.append("P08 Enterprise-ready remains blocked; P30-R0 proof-only implementation is allowed")

    dependency_blockers = (
        ("P15_CONTRACT_MIGRATION", "P15 contract/migration is not stable", "p15"),
        ("P17_PILOT", "P17 production Pilot is not complete", "p17"),
        ("P22_TRACE_WORKBENCH", "P22 Trace/DAG workbench is not stable", "p22"),
        ("P23_ALERT_INCIDENT", "P23 alert/incident chain is not stable", "p23"),
        ("P24_EVALUATION", "P24 evaluation/release gate evidence is not stable", "p24"),
        ("P25_RELEASE_TRAFFIC", "P25 release/traffic foundation is not stable", "p25"),
        ("P26_CANARY_RECOVERY", "P26 canary/effect recovery is not stable", "p26"),
        ("P27_OPERATE_COST", "P27 operate/fleet/cost is not stable", "p27"),
        ("P28_ADMIN_COMPLIANCE", "P28 admin/compliance/audit/retention is not stable", "p28"),
        ("P29_HA_DR", "P29 HA/DR gate is not stable", "p29"),
    )
    for blocker_id, reason, key in dependency_blockers:
        report = dependency_reports[key]
        if not _implementation_allowed(report):
            blockers.append(
                P30Blocker(
                    id=blocker_id,
                    status=str(_summary(report).get("preflight_status", "unknown")),
                    reason=reason,
                )
            )

    for marker, blocker_id, reason in REQUIRED_APPROVAL_MARKERS:
        if not _approval_confirmed(combined_text, marker):
            blockers.append(P30Blocker(id=blocker_id, status="missing_signed_marker", reason=reason))

    for invalid_marker, message in INVALID_APPROVAL_MARKERS:
        if _approval_confirmed(combined_text, invalid_marker):
            errors.append(message)

    if _approval_confirmed(combined_text, "P30_ENTERPRISE_READY_SIGNOFF_APPROVED") and not proof_only_enterprise_ready:
        errors.append("P30 Enterprise-ready signoff marker must be proof-only with enterprise_ready=false")
    if _approval_confirmed(combined_text, "P30_90_DAY_RULE_APPROVED") and not proof_only_timer_not_started:
        errors.append("P30 90-day rule marker must explicitly keep timer_start=false")
    if _approval_confirmed(combined_text, "P30_P31_INPUT_APPROVED") and not proof_only_no_legacy_delete:
        errors.append("P30 P31 input marker must be readiness-input-proof-only with no_legacy_delete=true")
    for marker, terms in P30_R1_APPROVAL_MARKERS:
        if _approval_confirmed(combined_text, marker) and not p30_r1_marker_results[marker]:
            errors.append(f"{marker} must include required terms: {', '.join(terms)}")

    implementation_blockers = blockers
    if proof_only_requested:
        implementation_blockers = [item for item in blockers if item.id != "P08_ENTERPRISE_GATE"]

    if static_safety.get("rollout_runtime_wired") and implementation_blockers:
        errors.append("P30 enterprise rollout runtime appears wired while prerequisites are missing")
    if not static_safety.get("static_safe"):
        errors.append("P30 static safety failed: P00/P08/P17/OpenAPI/legacy evidence is missing")

    if blockers:
        if "P30 preflight blocked" not in p30_sprint_text:
            errors.append("P30 sprint doc must explicitly record P30 preflight blocked while prerequisites are missing")
        for stop_line in REQUIRED_STOP_LINES:
            if stop_line not in p30_sprint_text:
                errors.append(f"P30 sprint doc missing stop-line constraint: {stop_line}")
        missing_plan = _missing_terms(p30_plan_text, REQUIRED_PLAN_TERMS)
        if missing_plan:
            errors.append(f"P30 rollout plan missing terms: {', '.join(missing_plan)}")
        missing_sprint = _missing_terms(p30_sprint_text, REQUIRED_SPRINT_TERMS)
        if missing_sprint:
            errors.append(f"P30 sprint doc missing terms: {', '.join(missing_sprint)}")
    else:
        warnings.append("P30 dependencies appear ready; legacy deletion remains P31 and requires 90-day evidence")

    ready_for_enterprise = not blockers and not errors
    ready_for_proof = proof_only_requested and not implementation_blockers and not errors
    implementation_allowed = ready_for_enterprise or ready_for_proof
    preflight_status = "blocked_preflight_only"
    if ready_for_enterprise:
        preflight_status = "ready_for_enterprise_rollout_planning"
    elif ready_for_proof:
        preflight_status = "ready_for_enterprise_rollout_proof"
    biao_observation_allowed = ready_for_proof and p30_r1_biao_observation_requested
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": preflight_status,
        "implementation_allowed": implementation_allowed,
        "enterprise_rollout_plan_allowed": implementation_allowed,
        "ga_action_matrix_freeze_allowed": implementation_allowed,
        "cohort_expansion_allowed": ready_for_enterprise,
        "enterprise_ready_signoff_allowed": ready_for_enterprise,
        "legacy_traffic_observation_allowed": implementation_allowed,
        "ga_timer_start_allowed": False,
        "legacy_deletion_allowed": False,
        "p31_removal_allowed": False,
        "p30_r0_proof_only": ready_for_proof,
        "p30_r1_biao_observation_requested": p30_r1_biao_observation_requested,
        "controlled_biao_production_observation_allowed": biao_observation_allowed,
        "production_observation_status": "ready_for_controlled_enablement" if biao_observation_allowed else "not_requested",
        "live_flag_enabled": False,
        "production_observation_execution_recorded": False,
        "p08_enterprise_gate_preserved": not _p08_enterprise_ready(dependency_reports["p08"]),
        "production_observation_allowed": biao_observation_allowed,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p30_sprint_text = _read_required(P30_SPRINT, errors)
    p30_plan_text = _read_required(P30_PLAN, errors)
    p00_text = _read_required(P00_ACTION_INVENTORY, errors)
    p08_text = _read_required(P08_SPRINT, errors)
    p17_text = _read_required(P17_SPRINT, errors)
    openapi_text = _read_required(OPENAPI_STAGE1A, errors)
    gateway_text = _read_required(GATEWAY_MAIN, errors)
    control_api_text = _read_required(CONTROL_API, errors)
    routes_text = _read_required(ROUTES_CORE, errors)

    dependency_reports = {
        "p02": p02.audit_repo(ROOT),
        "p08": p08.audit_repo(),
        "p15": p15.audit_repo(),
        "p17": p17.audit_repo(),
        "p22": p22.audit_repo(),
        "p23": p23.audit_repo(),
        "p24": p24.audit_repo(),
        "p25": p25.audit_repo(),
        "p26": p26.audit_repo(),
        "p27": p27.audit_repo(),
        "p28": p28.audit_repo(),
        "p29": p29.audit_repo(),
    }
    static_safety = audit_static_safety(
        p00_text,
        p08_text,
        p17_text,
        openapi_text,
        gateway_text,
        control_api_text,
        routes_text,
    )
    preflight = audit_preflight_texts(p30_sprint_text, p30_plan_text, dependency_reports, static_safety)
    runtime_proof = audit_runtime_proof_files()
    errors.extend(preflight["errors"])
    runtime_files = _existing_runtime_files()
    ready_statuses = {"ready_for_enterprise_rollout_planning", "ready_for_enterprise_rollout_proof"}
    if preflight["preflight_status"] not in ready_statuses and runtime_files:
        errors.append("P30 enterprise rollout runtime files exist while prerequisites are missing: " + ", ".join(runtime_files))
    if preflight["preflight_status"] in ready_statuses:
        errors.extend(runtime_proof["errors"])

    implementation_status = preflight["preflight_status"]
    if preflight["preflight_status"] in ready_statuses and not runtime_proof["errors"]:
        implementation_status = "core_modules_present"

    p08_summary = _summary(dependency_reports["p08"])
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_status": implementation_status,
        "implementation_allowed": preflight["implementation_allowed"],
        "enterprise_rollout_plan_allowed": preflight["enterprise_rollout_plan_allowed"],
        "ga_action_matrix_freeze_allowed": preflight["ga_action_matrix_freeze_allowed"],
        "cohort_expansion_allowed": preflight["cohort_expansion_allowed"],
        "enterprise_ready_signoff_allowed": preflight["enterprise_ready_signoff_allowed"],
        "legacy_traffic_observation_allowed": preflight["legacy_traffic_observation_allowed"],
        "ga_timer_start_allowed": preflight["ga_timer_start_allowed"],
        "legacy_deletion_allowed": preflight["legacy_deletion_allowed"],
        "p31_removal_allowed": preflight["p31_removal_allowed"],
        "p30_r0_proof_only": preflight["p30_r0_proof_only"],
        "p30_r1_biao_observation_requested": preflight["p30_r1_biao_observation_requested"],
        "controlled_biao_production_observation_allowed": preflight["controlled_biao_production_observation_allowed"],
        "production_observation_status": preflight["production_observation_status"],
        "live_flag_enabled": preflight["live_flag_enabled"],
        "production_observation_execution_recorded": preflight["production_observation_execution_recorded"],
        "p08_enterprise_gate_preserved": preflight["p08_enterprise_gate_preserved"],
        "production_observation_allowed": preflight["production_observation_allowed"],
        "blocker_count": len(preflight["blockers"]),
        "runtime_file_count": len(runtime_files),
        "p02_stage_b_ready": _p02_stage_b_ready(dependency_reports["p02"]),
        "p02_status": _p02_status(dependency_reports["p02"]),
        "p08_enterprise_ready": p08_summary.get("enterprise_ready"),
        "p08_pilot_ready": p08_summary.get("pilot_ready"),
        "p15_preflight_status": _summary(dependency_reports["p15"]).get("preflight_status"),
        "p17_preflight_status": _summary(dependency_reports["p17"]).get("preflight_status"),
        "p22_preflight_status": _summary(dependency_reports["p22"]).get("preflight_status"),
        "p23_preflight_status": _summary(dependency_reports["p23"]).get("preflight_status"),
        "p24_preflight_status": _summary(dependency_reports["p24"]).get("preflight_status"),
        "p25_preflight_status": _summary(dependency_reports["p25"]).get("preflight_status"),
        "p26_preflight_status": _summary(dependency_reports["p26"]).get("preflight_status"),
        "p27_preflight_status": _summary(dependency_reports["p27"]).get("preflight_status"),
        "p28_preflight_status": _summary(dependency_reports["p28"]).get("preflight_status"),
        "p29_preflight_status": _summary(dependency_reports["p29"]).get("preflight_status"),
        "p00_action_inventory_present": static_safety.get("p00_action_inventory_present"),
        "p08_gate_model_present": static_safety.get("p08_gate_model_present"),
        "p17_cohort_plan_present": static_safety.get("p17_cohort_plan_present"),
        "openapi_sdk_contract_present": static_safety.get("openapi_sdk_contract_present"),
        "legacy_route_static_present": static_safety.get("legacy_route_static_present"),
        "rollout_runtime_wired": static_safety.get("rollout_runtime_wired"),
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
    parser = argparse.ArgumentParser(description="Validate P30 Enterprise rollout/GA readiness preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P30 is ready for approved proof or future rollout planning; this does not imply Enterprise-ready",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P30 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P30 Enterprise rollout proof/planning implementation is not approved because prerequisites are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
