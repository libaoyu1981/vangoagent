from __future__ import annotations

import pytest

from app.gateway.resilience import ResilienceProofService
from app.persistence.failover_repo import InMemoryFailoverRepository
from app.persistence.ha_state_repo import InMemoryHAStateRepository
from app.persistence.leader_lease_repo import InMemoryLeaderLeaseRepository
from app.persistence.restore_orchestrator_repo import InMemoryRestoreOrchestratorRepository
from app.resilience import (
    ACTIVE_ACTIVE_ALLOWED,
    AUTOMATIC_CROSS_REGION_WRITE_FAILOVER_ALLOWED,
    DIRECT_REPLICA_SCALE_ALLOWED,
    ENTERPRISE_READY_CLAIM_ALLOWED,
    PRODUCTION_FAILOVER_ALLOWED,
    PRODUCTION_RESTORE_ALLOWED,
    RESTORE_IN_PLACE_ALLOWED,
    EndpointFailoverPlan,
    ExperimentState,
    FailureDomain,
    FailureExperiment,
    LeaseRecord,
    RestorePlan,
    StateInventoryItem,
    StatePlacement,
    SupportScopeDecision,
)
from scripts.p29_failover import build_failover_proof
from scripts.p29_leader_chaos import build_leader_chaos_proof
from scripts.p29_restore_drill import build_restore_drill_proof


def _state_item(name: str = "_RUNTIME_DRAINING") -> StateInventoryItem:
    return StateInventoryItem(
        name=name,
        state_owner="SRE+Backend",
        current_location=StatePlacement.PROCESS_LOCAL,
        consistency="per process",
        leader_election="required before replicas",
        lease="required",
        fencing="required",
        failure_domain=FailureDomain.PROCESS,
        rto="fixture RTO",
        rpo="fixture RPO",
        backup_restore="restore to isolated new target",
        failover="plan_only",
        failback="plan_only",
        rollback="safe single-primary",
        side_effect="Effect Journal reconciliation",
        verification="scope reconciliation and audit chain",
        ttl="required",
        persistence="shared store or single-primary controlled",
        recovery_semantics="unknown outcome -> reconciliation",
    )


def _lease(token: int = 1) -> LeaseRecord:
    return LeaseRecord(
        resource="scheduler/dispatcher",
        owner="node-a",
        ttl_seconds=30,
        fencing_token=token,
        renewal_deadline="2026-07-12T00:00:30Z",
    )


def _experiment() -> FailureExperiment:
    return FailureExperiment(
        name="node-failure",
        failure_domain=FailureDomain.NODE,
        state=ExperimentState.SIMULATED,
        duplicate_effect_count=0,
        split_brain_detected=False,
    )


def _endpoint_plan() -> EndpointFailoverPlan:
    return EndpointFailoverPlan(
        endpoint_id="endpoint-1",
        versioned_traffic_policy="traffic-policy-1",
        dns="DNS evidence required",
        tls="TLS evidence required",
        session_stickiness="preserved",
        in_flight_drain_terminate="drain",
        emergency_stop="manual",
        state=ExperimentState.PLANNED,
    )


def _restore_plan() -> RestorePlan:
    return RestorePlan(
        restore_id="restore-1",
        restore_order=(
            "Registry",
            "Approval",
            "Operation/Outbox/Effect",
            "Audit/Anchor",
            "Usage/Telemetry",
            "Content Ref",
            "Memory/Knowledge binding",
            "configuration",
            "credential reference",
        ),
        isolated_new_target="isolated-new-target",
        scope_reconciliation="required",
        audit_chain="verify",
        effect_journal="reconcile",
        secret_ref="secretref://restore",
        data_residency="fixture",
        kms="KMS runbook required",
        worm="WORM runbook required",
        anchor="anchor gap check",
    )


def _support_scope() -> SupportScopeDecision:
    return SupportScopeDecision(
        owner="owner-1",
        on_call_raci="on-call/RACI",
        tenant_notification="tenant notification",
        exercise_frequency="quarterly fixture",
        capacity_headroom="2x fixture",
        support_scope_cut="Product/Security/Architecture/SRE support-scope cut",
        manual_action_required=True,
        irreversible=False,
    )


def test_p29_dangerous_runtime_authority_flags_remain_closed() -> None:
    assert PRODUCTION_FAILOVER_ALLOWED is False
    assert PRODUCTION_RESTORE_ALLOWED is False
    assert ENTERPRISE_READY_CLAIM_ALLOWED is False
    assert ACTIVE_ACTIVE_ALLOWED is False
    assert AUTOMATIC_CROSS_REGION_WRITE_FAILOVER_ALLOWED is False
    assert DIRECT_REPLICA_SCALE_ALLOWED is False
    assert RESTORE_IN_PLACE_ALLOWED is False


def test_state_inventory_records_owner_location_rto_rpo_and_recovery_semantics() -> None:
    public = _state_item().public()

    assert public["state owner"] == "SRE+Backend"
    assert public["current location"] == "process-local"
    assert public["RTO"] == "fixture RTO"
    assert public["RPO"] == "fixture RPO"
    assert public["backup/restore"] == "restore to isolated new target"
    assert public["side effect"] == "Effect Journal reconciliation"
    assert public["verification"] == "scope reconciliation and audit chain"
    assert public["module-level mutable state"] is True


def test_leader_lease_fencing_rejects_stale_tokens_and_prevents_duplicate_effect() -> None:
    repo = InMemoryLeaderLeaseRepository()
    repo.acquire(_lease(2))

    assert repo.verify_fencing("scheduler/dispatcher", 2) is True
    assert repo.verify_fencing("scheduler/dispatcher", 1) is False
    with pytest.raises(ValueError, match="stale_fencing_token_rejected"):
        repo.acquire(_lease(1))

    public = repo.get("scheduler/dispatcher").public()
    assert public["split-brain"] is False
    assert public["duplicate external effect"] is False


def test_failure_experiment_blocks_production_traffic_and_requires_duplicate_effect_zero() -> None:
    public = _experiment().public()

    assert public["isolated failure experiment"] == "simulated"
    assert public["no production replica/traffic change"] is True
    assert public["no real failover/restore"] is True
    assert public["split-brain"] is False
    assert public["duplicate effect=0"] is True
    with pytest.raises(ValueError, match="no production replica/traffic change"):
        FailureExperiment("bad", FailureDomain.NODE, ExperimentState.SIMULATED, 0, False, True)


def test_endpoint_failover_and_restore_are_plan_only_new_target() -> None:
    endpoint = _endpoint_plan().public()
    restore = _restore_plan().public()

    assert endpoint["Endpoint failover"] == "endpoint-1"
    assert endpoint["Versioned Traffic Policy"] == "traffic-policy-1"
    assert endpoint["DNS"] == "DNS evidence required"
    assert endpoint["TLS"] == "TLS evidence required"
    assert endpoint["production_failover_allowed"] is False
    assert restore["isolated new target"] == "isolated-new-target"
    assert restore["ID map"] == "required"
    assert restore["scope reconciliation"] == "required"
    assert restore["audit chain"] == "verify"
    assert restore["Effect Journal"] == "reconcile"
    assert restore["SecretRef"] == "redacted"
    assert restore["production_restore_allowed"] is False
    assert restore["restore_in_place_allowed"] is False


def test_resilience_service_and_repositories_are_local_fixture_proofs() -> None:
    service = ResilienceProofService(
        inventory=(_state_item(),),
        lease=_lease(),
        experiments=(_experiment(),),
        endpoint_failover=_endpoint_plan(),
        restore=_restore_plan(),
        support_scope=_support_scope(),
    )
    state_repo = InMemoryHAStateRepository()
    failover_repo = InMemoryFailoverRepository()
    restore_repo = InMemoryRestoreOrchestratorRepository()

    state_repo.put(_state_item())
    failover_repo.put_experiment(_experiment())
    failover_repo.put_endpoint_plan(_endpoint_plan())
    restore_repo.put(_restore_plan())

    public = service.public()
    assert public["production_failover_allowed"] is False
    assert public["production_restore_allowed"] is False
    assert public["enterprise_ready_claim_allowed"] is False
    assert public["active_active_allowed"] is False
    assert state_repo.list_all()[0].name == "_RUNTIME_DRAINING"
    assert failover_repo.list_experiments()[0].public()["duplicate effect=0"] is True
    assert failover_repo.get_endpoint_plan("endpoint-1").public()["production_failover_allowed"] is False
    assert restore_repo.get("restore-1").public()["restore_in_place_allowed"] is False


def test_p29_helper_scripts_emit_expected_safe_fixture_proofs() -> None:
    leader = build_leader_chaos_proof()
    failover = build_failover_proof()
    restore = build_restore_drill_proof()

    assert leader["duplicate effect=0"] is True
    assert leader["no production replica/traffic change"] is True
    assert failover["production_failover_allowed"] is False
    assert failover["no real failover/restore"] is True
    assert restore["restore to isolated new target"] is True
    assert restore["production_restore_allowed"] is False
    assert restore["restore_in_place_allowed"] is False
