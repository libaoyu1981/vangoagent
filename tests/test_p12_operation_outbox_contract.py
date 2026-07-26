from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.gateway.resource_scope import ResourceScope, ScopeLevel
from app.persistence.audit_intent import (
    AuditReadinessError,
    KmsWormConfig,
    LocalTestAuditSigner,
    assert_production_kms_worm_ready,
    create_audit_intent,
    create_audit_receipt,
)
from app.persistence.effect_journal import InMemoryEffectJournal, SideEffectClass
from app.persistence.operation_repo import (
    IdempotencyConflict,
    InMemoryOperationRepository,
    OperationRequest,
    canonical_request_hash,
    replay_for_operation,
)
from app.persistence.operation_state import OperationState, OperationTransitionError, transition_operation
from app.persistence.outbox import InMemoryOutbox, OutboxLeaseError, OutboxStatus
from app.workers.operation_dispatcher import OperationDispatcher


def _scope() -> ResourceScope:
    return ResourceScope(
        scope_level=ScopeLevel.PROJECT,
        tenant_id="tenant-a",
        project_id="project-biao",
        resource_type="automation_job",
        resource_id="job-1",
    )


def _request(*, idempotency_key: str = "idem-1", body_digest: str = "sha256:body-a") -> OperationRequest:
    return OperationRequest(
        subject_id="user-1",
        credential_or_capability_version="cap-v1",
        action_code="automation.job.request_disable",
        resource_scope=_scope(),
        resource_type="automation_job",
        resource_id="job-1",
        body_digest=body_digest,
        query_digest="sha256:query-a",
        if_match="v1",
        idempotency_key=idempotency_key,
        request_id="req-1",
        trace_id="trace-1",
        public_summary={"content_included": False, "operation": "request-disable"},
    )


def test_operation_state_transition_requires_version_and_fencing() -> None:
    repo = InMemoryOperationRepository()
    record, replay = repo.create_or_replay(_request())
    assert replay is None

    queued = transition_operation(
        record,
        OperationState.QUEUED,
        expected_version=record.version,
        fencing_token=record.fencing_token,
        reason="accepted",
    )
    assert queued.version == 2
    assert queued.state == OperationState.QUEUED

    with pytest.raises(OperationTransitionError) as version_error:
        transition_operation(
            queued,
            OperationState.RUNNING,
            expected_version=record.version,
            fencing_token=queued.fencing_token,
            reason="stale writer",
        )
    assert version_error.value.code == "OPERATION_VERSION_MISMATCH"

    with pytest.raises(OperationTransitionError) as fencing_error:
        transition_operation(
            queued,
            OperationState.RUNNING,
            expected_version=queued.version,
            fencing_token="wrong-fence",
            reason="wrong worker",
        )
    assert fencing_error.value.code == "OPERATION_FENCING_MISMATCH"


def test_idempotency_replay_semantics_and_unknown_outcome() -> None:
    repo = InMemoryOperationRepository()
    record, replay = repo.create_or_replay(_request())
    assert replay is None
    assert canonical_request_hash(_request()) == record.request_hash

    same, same_replay = repo.create_or_replay(_request())
    assert same.operation_id == record.operation_id
    assert same_replay is not None
    assert same_replay.status_code == 202
    assert same_replay.replay_kind == "pending"

    with pytest.raises(IdempotencyConflict) as conflict:
        repo.create_or_replay(_request(body_digest="sha256:different"))
    assert conflict.value.status_code == 409

    queued = transition_operation(
        record,
        OperationState.QUEUED,
        expected_version=record.version,
        fencing_token=record.fencing_token,
        reason="queued",
    )
    repo.save(queued)
    assert replay_for_operation(queued).status_code == 409
    assert replay_for_operation(queued).replay_kind == "in_flight"

    unknown = repo.mark_unknown_outcome(queued)
    replay_unknown = replay_for_operation(unknown)
    assert replay_unknown.status_code == 503
    assert replay_unknown.replay_kind == "reconciliation_required"


def test_outbox_lease_fencing_and_duplicate_effect_recording() -> None:
    outbox = InMemoryOutbox()
    effects = InMemoryEffectJournal()
    message = outbox.enqueue(
        operation_id="op-1",
        event_type="operation.dispatch",
        dispatch_envelope={
            "idempotency_key": "effect-key-1",
            "side_effect_class": "external_write",
            "remote_effect_id": "remote-1",
            "reversible_until": "2026-07-13T00:00:00+00:00",
            "compensation": "manual_review",
            "owner": "backend",
        },
    )

    leased = outbox.lease(owner="worker-a", ttl=timedelta(seconds=1), now=datetime(2026, 7, 12, tzinfo=UTC))
    assert leased is not None
    assert leased.status == OutboxStatus.LEASED

    with pytest.raises(OutboxLeaseError) as fencing:
        outbox.mark_succeeded(message.message_id, fencing_token="wrong")
    assert fencing.value.code == "OUTBOX_FENCING_MISMATCH"

    dispatcher = OperationDispatcher(outbox=outbox, effect_journal=effects)
    first_effect = dispatcher._record_effect(leased)
    duplicate_effect = dispatcher._record_effect(leased)
    assert first_effect.effect_id == duplicate_effect.effect_id
    assert len(effects.all()) == 1

    outbox.mark_succeeded(leased.message_id, fencing_token=leased.fencing_token)
    assert outbox.get(leased.message_id).status == OutboxStatus.SUCCEEDED


def test_dispatcher_does_not_execute_external_provider_and_records_effect_once() -> None:
    outbox = InMemoryOutbox()
    effects = InMemoryEffectJournal()
    outbox.enqueue(
        operation_id="op-2",
        event_type="operation.dispatch",
        dispatch_envelope={"idempotency_key": "effect-key-2", "side_effect_class": "notification"},
    )
    dispatcher = OperationDispatcher(outbox=outbox, effect_journal=effects)

    result = dispatcher.dispatch_once()

    assert result is not None
    assert result["external_call_executed"] is False
    assert len(effects.all()) == 1
    assert dispatcher.dispatch_once() is None


def test_audit_intent_receipt_and_kms_worm_readiness() -> None:
    with pytest.raises(AuditReadinessError) as missing_prod:
        assert_production_kms_worm_ready(KmsWormConfig(mode="production", non_production=True))
    assert missing_prod.value.code == "PRODUCTION_KMS_WORM_NOT_READY"

    assert_production_kms_worm_ready(
        KmsWormConfig(
            mode="production",
            signer_ref="kms://signer",
            anchor_ref="anchor://daily",
            worm_ref="worm://bucket",
            object_lock_enabled=True,
            non_production=False,
        )
    )

    signer = LocalTestAuditSigner()
    intent = create_audit_intent(
        operation_id="op-3",
        tenant_id="tenant-a",
        action_code="automation.job.request_disable",
        resource_scope=_scope().normalized(),
        canonical_body={"body_digest": "sha256:body", "query_digest": "sha256:query"},
        signer=signer,
    )
    receipt = create_audit_receipt(intent=intent, result_summary={"status": "accepted"}, new_version="v2")

    assert intent.non_production is True
    assert intent.public()["signature_present"] is True
    assert receipt.operation_id == intent.operation_id
    assert receipt.public()["new_version"] == "v2"


def test_public_dtos_do_not_expose_raw_body_result_error_token_secret_or_paths() -> None:
    repo = InMemoryOperationRepository()
    record, _ = repo.create_or_replay(
        OperationRequest(
            subject_id="user-1",
            credential_or_capability_version="cap-v1",
            action_code="automation.job.request_disable",
            resource_scope=_scope(),
            resource_type="automation_job",
            resource_id="job-1",
            body_digest="sha256:prompt-secret-token-path",
            query_digest="sha256:query",
            if_match="v1",
            idempotency_key="idem-safe",
            public_summary={"content_included": False},
        )
    )
    effect = InMemoryEffectJournal().record_once(
        operation_id=record.operation_id,
        side_effect_class=SideEffectClass.IRREVERSIBLE,
        idempotency_key="effect-safe",
        owner="backend",
        irreversible_reason="approved irreversible test fixture",
        verification={"state": "pending"},
    )
    signer = LocalTestAuditSigner()
    intent = create_audit_intent(
        operation_id=record.operation_id,
        tenant_id="tenant-a",
        action_code=record.action_code,
        resource_scope=record.resource_scope,
        canonical_body={"body_digest": record.request_hash},
        signer=signer,
    )

    public_blob = f"{record.public()} {effect.public()} {intent.public()}".lower()
    assert "raw_body" not in public_blob
    assert "raw_result" not in public_blob
    assert "raw_error" not in public_blob
    assert "authorization:" not in public_blob
    assert "secret=" not in public_blob
    assert "c:\\\\" not in public_blob
