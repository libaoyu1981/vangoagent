from __future__ import annotations

import pytest

from app.gateway.canary import CanaryRecoveryProofService
from app.gateway.resource_scope import ResourceScope, ScopeContractError, ScopeLevel
from app.persistence.canary_repo import InMemoryCanaryRepository
from app.persistence.effect_journal_repo import InMemoryEffectJournalRepository
from app.release.canary import CanaryPlan, InFlightSessionPolicy, TrafficPolicyState
from app.release.effect_recovery import EffectDisposition, EffectJournalEntry, RecoveryVerification
from app.release.shadow_replay import ShadowReplayPlan, simulate_shadow_replay
from app.release.traffic_rollback import stop_new_traffic
from scripts.p26_traffic_rollback import build_fixture_policy


def _scope(project: str = "project-1") -> ResourceScope:
    return ResourceScope(
        scope_level=ScopeLevel.AGENT,
        tenant_id="tenant-1",
        project_id=project,
        agent_id="agent-1",
        environment_id="env-1",
    )


def _canary_plan(project: str = "project-1") -> CanaryPlan:
    policy = build_fixture_policy()
    return CanaryPlan(
        plan_id=f"plan-{project}",
        scope=_scope(project),
        policy=policy,
        state=TrafficPolicyState.CANARY,
        session_policy=InFlightSessionPolicy.DRAIN,
        stop_thresholds={"error_rate": 0.01},
        observation_window="15m",
        memory_overlay="overlay://canary",
        knowledge_snapshot="knowledge-snapshot-v1",
        side_effect_inventory_ref="inventory://p26",
        effect_owner="release-owner",
        operation_ref="operation://p26",
        audit_ref="audit://p26",
        fencing_token="fence-1",
        idempotency_key="idem-1",
    )


def _effect(
    disposition: EffectDisposition = EffectDisposition.COMPENSATION_SUCCEEDED,
    *,
    verification: str = "verification=passed",
) -> EffectJournalEntry:
    return EffectJournalEntry(
        effect_id=f"effect-{disposition.value}",
        effect_owner="release-owner",
        remote_effect_id=f"remote-{disposition.value}",
        idempotency_key=f"idem-{disposition.value}",
        side_effect_class="external_message",
        reversible_until="2026-07-13T00:00:00Z",
        compensation_handler="handler://compensate" if disposition == EffectDisposition.COMPENSATION_PENDING else None,
        manual_runbook="runbook://manual" if disposition == EffectDisposition.MANUAL_ACTION_REQUIRED else None,
        irreversible_reason="business-approved" if disposition == EffectDisposition.IRREVERSIBLE else None,
        ticket="REL-26",
        verification_state=verification,
        disposition=disposition,
    )


def test_shadow_replay_forbids_external_send_and_prod_pollution() -> None:
    plan = ShadowReplayPlan(
        replay_id="shadow-1",
        source_trace_id="trace-1",
        knowledge_snapshot="snapshot-1",
        memory_overlay="overlay://shadow",
    )

    result = simulate_shadow_replay(plan)
    assert result["external_effect_count"] == 0
    assert result["prod_memory_write_count"] == 0
    assert result["prod_knowledge_write_count"] == 0
    assert result["Memory/Knowledge prod pollution=0"] is True

    with pytest.raises(ValueError, match="forbids_im_webhook_high_risk"):
        ShadowReplayPlan("shadow-2", "trace-1", "snapshot-1", "overlay://shadow", ("IM",))
    with pytest.raises(ValueError, match="shadow_external_send_must_remain_disabled"):
        ShadowReplayPlan("shadow-3", "trace-1", "snapshot-1", "overlay://shadow", external_send_allowed=True)


def test_canary_plan_requires_inventory_owner_overlay_snapshot_and_keeps_production_closed() -> None:
    plan = _canary_plan()

    public = plan.public()
    assert public["production_canary_allowed"] is False
    assert public["external_send_in_shadow_allowed"] is False
    assert public["rollback_reverses_effects_claim_allowed"] is False
    assert public["incident_close_allowed"] is False
    assert public["prod_registry_index_changed"] is False

    with pytest.raises(ValueError, match="side_effect_inventory"):
        CanaryPlan(
            plan_id="bad",
            scope=_scope(),
            policy=build_fixture_policy(),
            state=TrafficPolicyState.CANARY,
            session_policy=InFlightSessionPolicy.DRAIN,
            stop_thresholds={"error_rate": 0.01},
            observation_window="15m",
            memory_overlay="overlay://canary",
            knowledge_snapshot="snapshot-1",
            side_effect_inventory_ref="",
            effect_owner="",
            operation_ref="operation://p26",
            audit_ref="audit://p26",
            fencing_token="fence-1",
            idempotency_key="idem-1",
        )


def test_traffic_rollback_splits_control_state_effects_and_verification() -> None:
    result = stop_new_traffic(
        operation_ref="operation://rollback",
        previous_deployment_id="deployment-bootstrap",
        fencing_token="fence-1",
        idempotency_key="idem-1",
    )

    public = result.public()
    assert public["traffic_state"] == "traffic_rolled_back"
    assert public["control_state_reverted"] is True
    assert public["outstanding_compensations"] == 1
    assert public["generic_green_allowed"] is False
    assert public["rollback_reverses_effects_claim_allowed"] is False


def test_effect_journal_requires_manual_irreversible_and_compensation_metadata() -> None:
    assert _effect().recovery_complete is True
    with pytest.raises(ValueError, match="manual_action_required_requires_manual_runbook"):
        EffectJournalEntry(
            effect_id="manual-missing",
            effect_owner="owner",
            remote_effect_id="remote",
            idempotency_key="idem",
            side_effect_class="manual",
            reversible_until=None,
            compensation_handler=None,
            manual_runbook=None,
            irreversible_reason=None,
            ticket="REL-26",
            verification_state="verification=pending",
            disposition=EffectDisposition.MANUAL_ACTION_REQUIRED,
        )
    with pytest.raises(ValueError, match="irreversible_effect_requires_reason"):
        EffectJournalEntry(
            effect_id="irreversible-missing",
            effect_owner="owner",
            remote_effect_id="remote",
            idempotency_key="idem",
            side_effect_class="irreversible",
            reversible_until=None,
            compensation_handler=None,
            manual_runbook=None,
            irreversible_reason=None,
            ticket="REL-26",
            verification_state="verification=passed",
            disposition=EffectDisposition.IRREVERSIBLE,
        )
    with pytest.raises(ValueError, match="compensation_pending_requires_compensation_handler"):
        EffectJournalEntry(
            effect_id="comp-missing",
            effect_owner="owner",
            remote_effect_id="remote",
            idempotency_key="idem",
            side_effect_class="external",
            reversible_until="2026-07-13T00:00:00Z",
            compensation_handler=None,
            manual_runbook=None,
            irreversible_reason=None,
            ticket="REL-26",
            verification_state="verification=pending",
            disposition=EffectDisposition.COMPENSATION_PENDING,
        )


def test_recovery_verification_controls_incident_close() -> None:
    verification = RecoveryVerification(
        verification_id="verification-1",
        alert_ref="alert://p26",
        trace_ref="trace://p26",
        eval_ref="eval://p26",
        release_ref="release://p26",
        audit_ref="audit://p26",
        evidence_ref="evidence://p26",
        runbook_ref="runbook://p26",
        verification_state="verification=passed",
    )

    assert verification.can_close_incident((_effect(),)) is True
    assert verification.can_close_incident((_effect(EffectDisposition.COMPENSATION_PENDING, verification="verification=pending"),)) is False


def test_repositories_are_scope_or_identity_bound() -> None:
    plan = _canary_plan()
    repo = InMemoryCanaryRepository()
    repo.put(plan)
    assert repo.get(plan.plan_id, scope=_scope()).plan_id == plan.plan_id
    with pytest.raises(ScopeContractError):
        repo.get(plan.plan_id, scope=_scope(project="project-2"))

    effect_repo = InMemoryEffectJournalRepository()
    effect = _effect()
    effect_repo.put(effect)
    assert effect_repo.get(effect.effect_id).effect_owner == "release-owner"
    with pytest.raises(ValueError, match="effect_journal_entry_duplicate"):
        effect_repo.put(effect)


def test_gateway_service_previews_do_not_enable_production_runtime() -> None:
    plan = _canary_plan()
    service = CanaryRecoveryProofService(plan)
    shadow = ShadowReplayPlan("shadow-1", "trace-1", "snapshot-1", "overlay://shadow")
    shadow_result = service.shadow_preview(shadow)
    rollback_result = service.stop_traffic_preview(operation_ref="operation://rollback", previous_deployment_id="deployment-bootstrap")
    recovery = RecoveryVerification(
        verification_id="verification-1",
        alert_ref="alert://p26",
        trace_ref="trace://p26",
        eval_ref="eval://p26",
        release_ref="release://p26",
        audit_ref="audit://p26",
        evidence_ref="evidence://p26",
        runbook_ref="runbook://p26",
        verification_state="verification=pending",
    )
    recovery_result = service.recovery_preview(verification=recovery, effects=(_effect(EffectDisposition.MANUAL_ACTION_REQUIRED, verification="verification=pending"),))

    assert shadow_result["external_effect_count"] == 0
    assert rollback_result["rollback_reverses_effects_claim_allowed"] is False
    assert recovery_result["incident_close_allowed"] is False
