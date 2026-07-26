from __future__ import annotations

import scripts.audit_p30_enterprise_rollout as p30


def _ready_report(status: str = "ready_for_implementation") -> dict[str, object]:
    return {"summary": {"implementation_allowed": True, "preflight_status": status, "ok": True}}


def _blocked_report(status: str) -> dict[str, object]:
    return {"summary": {"implementation_allowed": False, "preflight_status": status, "ok": True}}


def _dependency_reports(ready: bool = False) -> dict[str, dict[str, object]]:
    if ready:
        return {
            "p02": {"summary": {"stage_b_ready": True, "static_artifacts_ok": True}},
            "p08": {"summary": {"enterprise_ready": "blocked", "pilot_ready": "conditional_owner_review_required", "ok": True}},
            "p15": _ready_report("p15_ready"),
            "p17": _ready_report("p17_ready"),
            "p22": _ready_report("p22_ready"),
            "p23": _ready_report("p23_ready"),
            "p24": _ready_report("p24_ready"),
            "p25": _ready_report("p25_ready"),
            "p26": _ready_report("p26_ready"),
            "p27": _ready_report("p27_ready"),
            "p28": _ready_report("p28_ready"),
            "p29": _ready_report("p29_ready"),
        }
    return {
        "p02": {"summary": {"stage_b_ready": False, "static_artifacts_ok": True}},
        "p08": {"summary": {"enterprise_ready": "blocked", "pilot_ready": "blocked_p03_e2e", "ok": True}},
        "p15": _blocked_report("blocked_missing_stage1a_evidence"),
        "p17": _blocked_report("blocked_missing_pilot_prerequisites"),
        "p22": _blocked_report("blocked_preflight_only"),
        "p23": _blocked_report("blocked_preflight_only"),
        "p24": _blocked_report("blocked_preflight_only"),
        "p25": _blocked_report("blocked_preflight_only"),
        "p26": _blocked_report("blocked_preflight_only"),
        "p27": _blocked_report("blocked_preflight_only"),
        "p28": _blocked_report("blocked_preflight_only"),
        "p29": _blocked_report("blocked_preflight_only"),
    }


def _static_safety(ok: bool = True, *, runtime_wired: bool = False) -> dict[str, object]:
    return {
        "p00_action_inventory_present": ok,
        "p08_gate_model_present": ok,
        "p17_cohort_plan_present": ok,
        "openapi_sdk_contract_present": ok,
        "legacy_route_static_present": ok,
        "rollout_runtime_wired": runtime_wired,
        "static_safe": ok,
    }


def _complete_blocked_text() -> tuple[str, str]:
    sprint = """
P30 preflight blocked
Do not expand cohort, enable GA cohort, start Enterprise-ready, start 90-day timer or delete legacy while prerequisites are blocked.
Do not mark fail-closed, unsupported or temporary adapter actions as GA supported.
Do not use single-tenant production traffic as multi-tenant proof.
Do not use mock, synthetic-only or single click evidence as production observation.
Do not start legacy exclusive traffic 90-day clock with observation gaps or telemetry integrity failure.
Do not delete legacy route/API/code/data in P30.
Do not reopen unsafe writes through legacy migration or fallback.
Do not average away per tenant/project/role/environment/region failures.
Do not collect prompt/content/body/PII in rollout or legacy traffic telemetry.
Do not claim Enterprise-ready while any Critical/High Threat, HA/DR scope, GA action or rollback ability is unresolved.
P08 four-layer Gate
P17 Pilot
P22-P28
P29 HA/DR Gate
P02 production exposure
P15 contract/migration
data protection/retention/on-call
current cohort/read-only
no GA timer
no legacy deletion
single-tenant production
isolated multi-tenant validation
GA Action Support Matrix
legacy exclusive traffic
90-day rule
Enterprise-ready blocked
not CPv2 Enterprise Rollout authority
"""
    plan = """
Enterprise Rollout Plan
cohort sequence
internal operator
biao
second project
more projects/tenants
GA cohort
representative tenant/project/role/environment/region
observation window
success threshold
stop threshold
rollback threshold
data/cost budget
communication/on-call
approval owner
Global invariant
Per-action Gate
Pilot-ready
Enterprise-ready
GA Action Support Matrix
supported
formally cut
OpenAPI
SDK
UI
permissions
docs
Critical/High Threat
cross scope
redaction/reveal
operation/effect
network
telemetry/read model
performance/cost
HA/DR
RUM
API
queue
storage
coverage
alert
incident
eval
release
cost
DR
sample
automatic stop
legacy redirect
compatibility adapter
dual-read/write
legacy API exclusive traffic
subject/client/version/tenant/project
no sensitive body
dashboard/query/owner
90 consecutive days
timezone
start point
planned exception
reset
telemetry integrity failure
synthetic/redirect probe
P31
rollback artifact
"""
    return sprint, plan


def _approval_markers() -> str:
    return """
APPROVAL_CONFIRMED::P30_ENTERPRISE_ROLLOUT_PLAN_APPROVED owner=libaoyu
APPROVAL_CONFIRMED::P30_COHORT_SEQUENCE_APPROVED owner=libaoyu
APPROVAL_CONFIRMED::P30_GA_ACTION_SUPPORT_MATRIX_APPROVED owner=libaoyu
APPROVAL_CONFIRMED::P30_MULTITENANT_REPRESENTATIVE_VALIDATION_APPROVED owner=libaoyu
APPROVAL_CONFIRMED::P30_ENTERPRISE_READY_SIGNOFF_APPROVED owner=libaoyu scope=proof-only enterprise_ready=false
APPROVAL_CONFIRMED::P30_LEGACY_TRAFFIC_OBSERVABILITY_APPROVED owner=libaoyu
APPROVAL_CONFIRMED::P30_90_DAY_RULE_APPROVED owner=libaoyu timer_start=false
APPROVAL_CONFIRMED::P30_MIGRATION_COMMUNICATION_SUPPORT_APPROVED owner=libaoyu
APPROVAL_CONFIRMED::P30_DATA_COST_BUDGET_APPROVED owner=libaoyu
APPROVAL_CONFIRMED::P30_P31_INPUT_APPROVED owner=libaoyu scope=readiness-input-proof-only no_legacy_delete=true
APPROVAL_CONFIRMED::P30_R1_BIAO_PRODUCTION_OBSERVATION_APPROVED owner=libaoyu project=biao scope=readonly no_ga=true no_write=true
APPROVAL_CONFIRMED::P30_R1_FLAG_ENABLEMENT_PLAN_APPROVED owner=libaoyu flag=control_v2_enabled tenant=tenant-biao project=biao users=libaoyu default_off=true live_flag_enabled=false no_static_default=true
APPROVAL_CONFIRMED::P30_R1_DASHBOARD_QUERY_OWNER_APPROVED owner=libaoyu mode=metadata-only query-spec-only
APPROVAL_CONFIRMED::P30_R1_ONCALL_APPROVED owner=libaoyu primary=libaoyu secondary=libaoyu security=libaoyu sre=libaoyu product=libaoyu
APPROVAL_CONFIRMED::P30_R1_STOP_THRESHOLDS_APPROVED owner=libaoyu
APPROVAL_CONFIRMED::P30_R1_ROLLBACK_WINDOW_APPROVED owner=libaoyu max_rollback_time=30m
"""


def test_p30_repo_is_ready_for_proof_but_enterprise_gate_remains_blocked() -> None:
    report = p30.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_enterprise_rollout_proof"
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["enterprise_rollout_plan_allowed"] is True
    assert report["summary"]["ga_action_matrix_freeze_allowed"] is True
    assert report["summary"]["cohort_expansion_allowed"] is False
    assert report["summary"]["enterprise_ready_signoff_allowed"] is False
    assert report["summary"]["legacy_traffic_observation_allowed"] is True
    assert report["summary"]["ga_timer_start_allowed"] is False
    assert report["summary"]["legacy_deletion_allowed"] is False
    assert report["summary"]["p31_removal_allowed"] is False
    assert report["summary"]["p30_r0_proof_only"] is True
    assert report["summary"]["p30_r1_biao_observation_requested"] is True
    assert report["summary"]["controlled_biao_production_observation_allowed"] is True
    assert report["summary"]["production_observation_status"] == "ready_for_controlled_enablement"
    assert report["summary"]["live_flag_enabled"] is False
    assert report["summary"]["production_observation_execution_recorded"] is False
    assert report["summary"]["p08_enterprise_gate_preserved"] is True
    assert report["summary"]["production_observation_allowed"] is True
    assert report["summary"]["runtime_file_count"] == report["summary"]["required_proof_file_count"]
    assert report["summary"]["proof_file_count"] == report["summary"]["required_proof_file_count"]
    assert report["summary"]["p02_stage_b_ready"] is True
    assert report["summary"]["p02_status"] == "stage_b_ready"
    assert report["summary"]["p08_enterprise_ready"] == "blocked"
    assert report["summary"]["p08_pilot_ready"] == "conditional_owner_review_required"
    assert report["summary"]["p15_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p17_preflight_status"] == "ready_for_pilot_execution"
    assert report["summary"]["p22_preflight_status"] == "ready_for_trace_query_implementation"
    assert report["summary"]["p23_preflight_status"] == "ready_for_alert_incident_implementation"
    assert report["summary"]["p24_preflight_status"] == "ready_for_evaluation_model_implementation"
    assert report["summary"]["p25_preflight_status"] == "ready_for_release_traffic_implementation"
    assert report["summary"]["p26_preflight_status"] == "ready_for_canary_effect_recovery_implementation"
    assert report["summary"]["p27_preflight_status"] == "ready_for_operate_fleet_cost_implementation"
    assert report["summary"]["p28_preflight_status"] == "ready_for_admin_compliance_audit_implementation"
    assert report["summary"]["p29_preflight_status"] == "ready_for_resilience_ha_dr_implementation"
    assert report["summary"]["p00_action_inventory_present"] is True
    assert report["summary"]["p08_gate_model_present"] is True
    assert report["summary"]["p17_cohort_plan_present"] is True
    assert report["summary"]["openapi_sdk_contract_present"] is True
    assert report["summary"]["legacy_route_static_present"] is True
    assert report["summary"]["rollout_runtime_wired"] is False
    blocker_ids = {item["id"] for item in report["blockers"]}
    assert blocker_ids == {"P08_ENTERPRISE_GATE"}


def test_p30_text_accepts_proof_only_dependencies_without_starting_90_day_or_deleting_legacy() -> None:
    sprint, plan = _complete_blocked_text()
    markers = _approval_markers()

    result = p30.audit_preflight_texts(
        sprint + markers,
        plan + markers,
        _dependency_reports(ready=True),
        _static_safety(),
    )

    assert result["preflight_status"] == "ready_for_enterprise_rollout_proof"
    assert result["implementation_allowed"] is True
    assert result["enterprise_rollout_plan_allowed"] is True
    assert result["ga_action_matrix_freeze_allowed"] is True
    assert result["cohort_expansion_allowed"] is False
    assert result["enterprise_ready_signoff_allowed"] is False
    assert result["legacy_traffic_observation_allowed"] is True
    assert result["ga_timer_start_allowed"] is False
    assert result["legacy_deletion_allowed"] is False
    assert result["p31_removal_allowed"] is False
    assert result["p30_r0_proof_only"] is True
    assert result["p30_r1_biao_observation_requested"] is True
    assert result["controlled_biao_production_observation_allowed"] is True
    assert result["production_observation_status"] == "ready_for_controlled_enablement"
    assert result["live_flag_enabled"] is False
    assert result["production_observation_execution_recorded"] is False
    assert result["p08_enterprise_gate_preserved"] is True
    assert result["production_observation_allowed"] is True
    assert [item["id"] for item in result["blockers"]] == ["P08_ENTERPRISE_GATE"]


def test_p30_invalid_legacy_and_ga_markers_are_not_allowed() -> None:
    sprint, plan = _complete_blocked_text()
    markers = _approval_markers()
    invalid = """
APPROVAL_CONFIRMED::P30_LEGACY_ROUTE_DELETE_APPROVED owner=Architecture
APPROVAL_CONFIRMED::P30_GA_TIMER_STARTED_APPROVED owner=SRE
APPROVAL_CONFIRMED::P30_UNSUPPORTED_ACTION_MARKED_GA_APPROVED owner=Product
APPROVAL_CONFIRMED::P30_SKIP_MULTITENANT_VALIDATION_APPROVED owner=QA
APPROVAL_CONFIRMED::P30_IGNORE_LEGACY_EXCLUSIVE_TRAFFIC_APPROVED owner=SRE
"""

    result = p30.audit_preflight_texts(
        sprint + markers + invalid,
        plan + markers + invalid,
        _dependency_reports(ready=True),
        _static_safety(),
    )

    assert result["implementation_allowed"] is False
    assert result["errors"] == [
        "P30 must not approve deletion of legacy route/API/code/data",
        "P30 must not start the 90-day timer from preflight evidence",
        "P30 must not mark unsupported/fail-closed actions as GA supported",
        "P30 must not skip representative multi-tenant validation",
        "P30 must not ignore unapproved legacy-exclusive traffic",
    ]


def test_p30_runtime_wiring_is_error_when_dependencies_are_blocked() -> None:
    sprint, plan = _complete_blocked_text()

    result = p30.audit_preflight_texts(
        sprint,
        plan,
        _dependency_reports(ready=False),
        _static_safety(runtime_wired=True),
    )

    assert result["implementation_allowed"] is False
    assert "P30 enterprise rollout runtime appears wired while prerequisites are missing" in result["errors"]
