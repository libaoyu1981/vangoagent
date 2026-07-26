from __future__ import annotations

import pytest

from app.enterprise_rollout import (
    COHORT_EXPANSION_ALLOWED,
    COLLECT_SENSITIVE_BODY_ALLOWED,
    CONTROLLED_BIAO_PRODUCTION_OBSERVATION_ALLOWED,
    ENTERPRISE_READY_CLAIM_ALLOWED,
    GA_TIMER_START_ALLOWED,
    LEGACY_DELETION_ALLOWED,
    LIVE_FLAG_ENABLED,
    P31_REMOVAL_ALLOWED,
    BiaoProductionObservationPlan,
    CohortLayer,
    CohortState,
    GaActionMatrixRow,
    LegacyTrafficObservationRule,
    LegacyTrafficRecord,
    MultiTenantValidationPlan,
    P31InputPackageProof,
    RolloutStopPolicy,
    SupportDisposition,
    build_default_biao_observation_plan,
)
from app.gateway.enterprise_rollout import EnterpriseRolloutProofService
from app.persistence.ga_action_matrix_repo import InMemoryGaActionMatrixRepository
from app.persistence.legacy_traffic_repo import InMemoryLegacyTrafficRepository
from app.persistence.rollout_cohort_repo import InMemoryRolloutCohortRepository
from scripts.p30_expand_cohort import build_cohort_expansion_proof
from scripts.p30_legacy_traffic_report import build_legacy_traffic_report
from scripts.p30_start_ga_timer import build_ga_timer_proof


def _cohort() -> CohortLayer:
    return CohortLayer(
        layer="0 internal operator",
        scope="internal operator current cohort/read-only",
        representative_coverage="representative tenant/project/role/environment/region",
        observation_window="proof window only",
        success_threshold="cross scope/raw/unauthorized success = 0",
        stop_threshold="automatic stop on cross-scope diff",
        rollback_threshold="disable cohort flag and return to hardened legacy read-only",
        data_cost_budget="approved data/cost budget proof",
        communication_on_call="communication/on-call owner",
        approval_owner="libaoyu",
        state=CohortState.BLOCKED_ENTERPRISE_GATE,
    )


def _ga_row() -> GaActionMatrixRow:
    return GaActionMatrixRow(
        action_code="control.read.overview",
        owner="libaoyu",
        support_disposition=SupportDisposition.SUPPORTED,
        per_action_gate="Global invariant, Per-action Gate, Pilot-ready, Enterprise-ready evidence required",
        public_contract="OpenAPI/SDK/UI/permissions/docs aligned",
        rollback="safe rollback or Effect Journal/manual/irreversible statement",
        evidence="test/dashboard/runbook/incident link",
    )


def _legacy_rule() -> LegacyTrafficObservationRule:
    return LegacyTrafficObservationRule(
        timezone="Asia/Shanghai",
        start_point="not started",
        planned_exception="planned exception list required",
        reset="observation gap or telemetry integrity failure resets",
        telemetry_integrity_failure="reset",
    )


def test_p30_dangerous_runtime_authority_flags_remain_closed() -> None:
    assert ENTERPRISE_READY_CLAIM_ALLOWED is False
    assert COHORT_EXPANSION_ALLOWED is False
    assert GA_TIMER_START_ALLOWED is False
    assert LEGACY_DELETION_ALLOWED is False
    assert P31_REMOVAL_ALLOWED is False
    assert COLLECT_SENSITIVE_BODY_ALLOWED is False
    assert CONTROLLED_BIAO_PRODUCTION_OBSERVATION_ALLOWED is True
    assert LIVE_FLAG_ENABLED is False


def test_cohort_repo_rejects_enabled_cohort_and_public_contract_is_read_only() -> None:
    repo = InMemoryRolloutCohortRepository()
    repo.put(_cohort())

    public = repo.get("0 internal operator").public()
    assert public["current cohort/read-only"] is True
    assert public["enabled"] is False
    assert public["cohort_expansion_allowed"] is False
    assert public["representative tenant/project/role/environment/region"]

    with pytest.raises(ValueError, match="p30_r0_must_not_enable_cohort"):
        repo.put(
            CohortLayer(
                layer="bad",
                scope="bad",
                representative_coverage="bad",
                observation_window="bad",
                success_threshold="bad",
                stop_threshold="bad",
                rollback_threshold="bad",
                data_cost_budget="bad",
                communication_on_call="bad",
                approval_owner="bad",
                enabled=True,
            )
        )


def test_ga_action_matrix_rejects_temporary_or_unsupported_as_supported() -> None:
    repo = InMemoryGaActionMatrixRepository()
    repo.put(_ga_row())

    public = repo.get("control.read.overview").public()
    assert public["support disposition"] == "supported"
    assert public["OpenAPI/SDK/UI/permissions/docs"] == "OpenAPI/SDK/UI/permissions/docs aligned"
    assert public["unsupported_action_marked_ga_allowed"] is False

    for disposition in (
        SupportDisposition.FAIL_CLOSED,
        SupportDisposition.UNSUPPORTED,
        SupportDisposition.COMPATIBILITY_ADAPTER,
    ):
        with pytest.raises(ValueError, match="temporary_or_unsupported_action_not_ga_supported"):
            GaActionMatrixRow(
                action_code=f"bad.{disposition.value}",
                owner="libaoyu",
                support_disposition=disposition,
                per_action_gate="missing",
                public_contract="missing",
                rollback="missing",
                evidence="missing",
            )


def test_legacy_traffic_observation_is_metadata_only_and_timer_not_started() -> None:
    repo = InMemoryLegacyTrafficRepository()
    repo.add_record(
        LegacyTrafficRecord(
            traffic_class="legacy redirect",
            subject="subject-redacted",
            client="web",
            version="v2-proof",
            tenant="tenant-redacted",
            project="project-redacted",
            dashboard_query_owner="SRE dashboard/query/owner",
            synthetic_redirect_probe=True,
        )
    )
    repo.set_rule(_legacy_rule())

    record = repo.list_records()[0].public()
    rule = repo.get_rule().public()
    assert record["no sensitive body"] is True
    assert record["synthetic/redirect probe"] is True
    assert "subject-redacted/web/v2-proof/tenant-redacted/project-redacted" == record[
        "subject/client/version/tenant/project"
    ]
    assert rule["timer_started"] is False
    assert rule["ga_timer_start_allowed"] is False
    assert rule["telemetry integrity failure"] == "reset"

    with pytest.raises(ValueError, match="p30_r0_must_not_start_90_day_timer"):
        repo.set_rule(
            LegacyTrafficObservationRule(
                timezone="UTC",
                start_point="bad",
                planned_exception="bad",
                reset="bad",
                telemetry_integrity_failure="bad",
                timer_started=True,
            )
        )


def test_enterprise_rollout_service_preserves_p08_blocked_and_p31_no_delete() -> None:
    observation = build_default_biao_observation_plan()
    service = EnterpriseRolloutProofService(
        cohorts=(_cohort(),),
        ga_action_matrix=(_ga_row(),),
        multitenant_validation=MultiTenantValidationPlan(
            tenant_project_role_environment_region="representative tenant/project/role/environment/region",
            single_tenant_production="not proof",
            isolated_multi_tenant_validation="required",
            per_scope_failure_reporting="per-scope, not averaged",
        ),
        stop_policy=RolloutStopPolicy(
            cross_scope="automatic stop",
            redaction_reveal="raw exposure stop",
            operation_effect="unauthorized action stop",
            network="ACL anomaly stop",
            telemetry_read_model="telemetry integrity failure stop",
            performance_cost="cost threshold stop",
            ha_dr="HA/DR failure stop",
            legacy_exclusive_traffic="observation gap reset",
        ),
        legacy_records=(
            LegacyTrafficRecord(
                traffic_class="compatibility adapter",
                subject="subject-redacted",
                client="sdk",
                version="v1-adapter",
                tenant="tenant-redacted",
                project="project-redacted",
                dashboard_query_owner="Backend dashboard/query/owner",
            ),
        ),
        legacy_observation_rule=_legacy_rule(),
        p31_input=P31InputPackageProof(
            migration_guide="migration guide",
            support_escalation="support escalation",
            rollback_artifact="rollback artifact",
            client_owner_list="client owner list",
            dependency_scan_input="dependency scan input",
        ),
        biao_observation=observation,
    )
    public = service.public()

    assert public["P08_ENTERPRISE_GATE"] == "blocked"
    assert public["Enterprise-ready blocked"] is True
    assert public["not GA"] is True
    assert public["ga_timer_start_allowed"] is False
    assert public["legacy_deletion_allowed"] is False
    assert public["P31"]["no legacy deletion"] is True
    assert public["no sensitive body"] is True
    assert public["controlled_biao_production_observation_allowed"] is True
    assert public["live_flag_enabled"] is False
    assert public["P30-R1 biao production observation"]["cohort"]["project"] == "biao"
    assert public["P30-R1 biao production observation"]["live execution"]["production observation execution recorded"] is False


def test_p30_r1_biao_observation_defaults_are_scoped_metadata_only_and_rollback_ready() -> None:
    plan: BiaoProductionObservationPlan = build_default_biao_observation_plan()
    public = plan.public()

    assert public["P30-R1 biao production observation"] is True
    assert public["cohort"]["tenant"] == "tenant-biao"
    assert public["cohort"]["project"] == "biao"
    assert public["cohort"]["users / groups"] == ["libaoyu"]
    assert public["cohort"]["flag default off"] is True
    assert public["cohort"]["live_flag_enabled"] is False
    assert public["cohort"]["controlled_biao_production_observation_allowed"] is True
    assert public["observation window"]["timezone"] == "Asia/Shanghai"
    assert public["observation window"]["minimum sample"] == {
        "sessions": 20,
        "route views": 100,
        "API requests": 500,
    }
    assert all(item["owner"] == "libaoyu" for item in public["dashboards"])
    assert all(item["no sensitive body"] is True for item in public["dashboards"])
    assert public["on-call"]["primary"] == "libaoyu"
    assert public["on-call"]["response SLA"] == "15m acknowledge; 30m flag rollback decision"
    assert public["stop thresholds"]["cross_scope_diff"] == ">0 immediate stop"
    assert public["stop thresholds"]["raw_exposure"] == ">0 immediate stop"
    assert public["rollback"]["max rollback time"] == "30m"
    assert public["rollback"]["flag to disable"] == "control_v2_enabled for tenant-biao/project=biao/user=libaoyu cohort"
    assert public["live execution"]["live_flag_enabled"] is False
    assert public["not Enterprise-ready"] is True
    assert public["not GA"] is True
    assert public["no 90-day timer"] is True
    assert public["no legacy deletion"] is True


def test_p30_helper_scripts_emit_safe_proofs() -> None:
    cohort = build_cohort_expansion_proof()
    legacy = build_legacy_traffic_report()
    timer = build_ga_timer_proof()

    assert cohort["cohort_expansion_allowed"] is False
    assert cohort["Enterprise-ready blocked"] is True
    assert cohort["no GA timer"] is True
    assert legacy["subject/client/version/tenant/project"] == "metadata-only; no sensitive body"
    assert legacy["telemetry integrity failure"] == "reset"
    assert timer["timer_started"] is False
    assert timer["ga_timer_start_allowed"] is False
