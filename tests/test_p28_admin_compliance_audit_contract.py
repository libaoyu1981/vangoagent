from __future__ import annotations

import pytest

from app.admin_identity import (
    BACKUP_SECRET_DISPLAY_ALLOWED,
    CREDENTIAL_SECRET_DISPLAY_ALLOWED,
    PRODUCTION_R4_ADMIN_ACTION_ALLOWED,
    TOKEN_DISPLAY_ALLOWED,
    AdminScope,
    AdminScopeLevel,
    CapabilityBundleAssignment,
    CredentialLifecycle,
    IdentityKind,
    ImpersonationSession,
)
from app.compliance import (
    COMPLIANCE_UI_FAKE_CAPABILITY_ALLOWED,
    POLICY_ENFORCE_ALLOWED,
    R4_DELETE_RESTORE_ALLOWED,
    RESTORE_IN_PLACE_ALLOWED,
    SENSITIVE_EXPORT_ALLOWED,
    AuditAnchorVerification,
    AuditEvent,
    BackupRestoreEvidence,
    CompliancePosture,
    ComplianceStatus,
    DeleteDryRunImpact,
    PolicyRecord,
    PolicyState,
    VerificationState,
)
from app.gateway.admin_identity import AdminIdentityProofService
from app.gateway.compliance import ComplianceProofService
from app.persistence.backup_restore_repo import InMemoryBackupRestoreRepository
from app.persistence.compliance_repo import InMemoryComplianceRepository
from app.persistence.legal_hold_repo import InMemoryLegalHoldRepository, LegalHoldRecord
from app.persistence.retention_delete_repo import InMemoryRetentionDeleteRepository
from scripts.p28_audit_anchor_verify import build_anchor_verify_proof
from scripts.p28_restore_drill import build_restore_drill_proof
from scripts.p28_retention_delete import build_retention_delete_proof


def _scope() -> AdminScope:
    return AdminScope(AdminScopeLevel.PROJECT, "tenant-1", "project-1", "project.admin.read")


def _credential() -> CredentialLifecycle:
    return CredentialLifecycle(
        credential_type="api_key",
        credential_id="cred-1",
        owner="owner-1",
        rotation="manual_fixture",
        revoke="supported_by_contract",
        expiry="2026-07-13T00:00:00Z",
        last_used="2026-07-12T00:00:00Z",
        token="secret-token",
        credential_secret="secret-value",
    )


def _assignment() -> CapabilityBundleAssignment:
    return CapabilityBundleAssignment(
        subject_id="svc-1",
        identity_kind=IdentityKind.SERVICE_ACCOUNT,
        bundle_id="project-admin-readonly",
        scope=_scope(),
        capability_version="cap-v1",
        credential=_credential(),
    )


def _posture(status: ComplianceStatus = ComplianceStatus.GAP_UNSUPPORTED) -> CompliancePosture:
    return CompliancePosture(
        control="kms-worm",
        evidence="gap/unsupported",
        owner="owner-1",
        status=status,
        last_checked="2026-07-12T00:00:00Z",
        gap="KMS/WORM upstream not production-proven",
        exception=None,
        expiry=None,
    )


def _policy() -> PolicyRecord:
    return PolicyRecord(
        policy_id="policy-1",
        version="v1",
        scope="project/project-1",
        state=PolicyState.DRY_RUN,
        hits=0,
        false_positive=0.0,
        exception=None,
        owner="owner-1",
        rollback="v0",
    )


def _anchor() -> AuditAnchorVerification:
    return AuditAnchorVerification(
        tenant_partition="tenant-1",
        production_signing=False,
        anchor="mock-anchor",
        state=VerificationState.PASSED,
        checked_events=1_000_000,
        online_blocking=False,
    )


def _delete() -> DeleteDryRunImpact:
    return DeleteDryRunImpact(
        data_class="metadata",
        data_residency="fixture",
        legal_hold=True,
        affected_records=3,
        hold_check="active_legal_hold_found",
        reason="fixture",
        ticket="P28-R0",
    )


def _restore() -> BackupRestoreEvidence:
    return BackupRestoreEvidence(
        backup_id="backup-1",
        restore_target="new-target",
        rpo_rto="fixture RPO/RTO",
        encrypted=True,
        secret_ref="secretref://backup",
        internal_path="/internal/path",
        verification="passed",
    )


def test_admin_identity_redacts_token_secret_and_blocks_wildcard_human_permission() -> None:
    public = _assignment().public()

    assert TOKEN_DISPLAY_ALLOWED is False
    assert CREDENTIAL_SECRET_DISPLAY_ALLOWED is False
    assert BACKUP_SECRET_DISPLAY_ALLOWED is False
    assert PRODUCTION_R4_ADMIN_ACTION_ALLOWED is False
    assert public["credential_lifecycle"]["token"] is None
    assert public["credential_lifecycle"]["credential_secret"] is None
    assert public["service account"] is True
    assert public["workload identity"] is False

    with pytest.raises(ValueError, match="wildcard_or_demo_human_permission_forbidden"):
        CapabilityBundleAssignment("user-1", IdentityKind.HUMAN, "*", _scope(), "cap-v1")


def test_impersonation_and_break_glass_preserve_original_actor_reason_ticket_ttl() -> None:
    session = ImpersonationSession(
        resulting_subject="subject-2",
        original_actor="subject-1",
        reason="support",
        ticket="INC-1",
        ttl_seconds=300,
        authn_assurance="mfa",
        mode="break-glass",
    )

    public = session.public()
    assert public["original actor"] == "subject-1"
    assert public["reason"] == "support"
    assert public["ticket"] == "INC-1"
    assert public["TTL"] == 300
    assert public["break-glass"] is True
    assert public["original_actor_preserved_in_audit"] is True


def test_compliance_posture_does_not_allow_configuration_only_green() -> None:
    with pytest.raises(ValueError, match="configuration_only_evidence"):
        CompliancePosture(
            control="scim",
            evidence="configuration-only",
            owner="owner",
            status=ComplianceStatus.OK,
            last_checked="2026-07-12T00:00:00Z",
            gap=None,
            exception=None,
            expiry=None,
        )

    public = _posture().public()
    assert public["status"] == "gap/unsupported"
    assert public["compliance UI fake capability"] is False
    assert COMPLIANCE_UI_FAKE_CAPABILITY_ALLOWED is False


def test_audit_event_and_anchor_redact_raw_content_and_do_not_block_online_verify() -> None:
    event = AuditEvent(
        actor="actor-1",
        credential_type="session",
        credential_id="cred-1",
        authn_assurance="mfa",
        action="policy.dry_run.create",
        resource="policy-1",
        scope="project/project-1",
        before_after_version="v0->v1",
        reason="fixture",
        ticket="P28-R0",
        request_trace="req/trace",
        operation="op-1",
        result="succeeded",
        time="2026-07-12T00:00:00Z",
    ).public()
    anchor = _anchor().public()

    assert event["credential"] is None
    assert event["token"] is None
    assert event["raw_content"] is None
    assert event["internal path"] is None
    assert anchor["incremental verify"] is True
    assert anchor["online_blocking"] is False
    assert anchor["checked_events"] == 1_000_000


def test_delete_restore_policy_and_sensitive_export_remain_closed() -> None:
    delete_public = _delete().public()
    restore_public = _restore().public()
    service = ComplianceProofService(_posture(), _policy(), _anchor(), _delete(), _restore()).public()

    assert SENSITIVE_EXPORT_ALLOWED is False
    assert POLICY_ENFORCE_ALLOWED is False
    assert R4_DELETE_RESTORE_ALLOWED is False
    assert RESTORE_IN_PLACE_ALLOWED is False
    assert delete_public["Delete"] == "blocked_by_legal_hold"
    assert delete_public["r4_delete_restore_allowed"] is False
    assert restore_public["Restore"] == "new_target_only"
    assert restore_public["SecretRef"] == "redacted"
    assert restore_public["internal_path"] is None
    assert service["sensitive reveal/export"] is False
    assert service["policy_enforce_allowed"] is False
    assert service["r4_delete_restore_allowed"] is False


def test_admin_identity_service_and_repositories_are_local_fixture_proofs() -> None:
    admin_service = AdminIdentityProofService(_assignment())
    compliance_repo = InMemoryComplianceRepository()
    legal_hold_repo = InMemoryLegalHoldRepository()
    delete_repo = InMemoryRetentionDeleteRepository()
    restore_repo = InMemoryBackupRestoreRepository()

    compliance_repo.put_posture("kms-worm", _posture())
    compliance_repo.put_policy(_policy())
    legal_hold_repo.put(LegalHoldRecord("hold-1", "project/project-1", "metadata", "owner", "reason", "ticket"))
    delete_repo.put_dry_run("delete-1", _delete())
    restore_repo.put(_restore())

    assert admin_service.public()["token never displayed"] is True
    assert compliance_repo.get_posture("kms-worm").status == ComplianceStatus.GAP_UNSUPPORTED
    assert compliance_repo.get_policy("policy-1", "v1").state == PolicyState.DRY_RUN
    assert legal_hold_repo.active_for_scope("project/project-1")[0].public()["rollback_can_disable"] is False
    assert delete_repo.get_dry_run("delete-1").decision() == "blocked_by_legal_hold"
    assert restore_repo.get("backup-1").public()["no internal path"] is True


def test_p28_helper_scripts_emit_expected_safe_fixture_proofs() -> None:
    anchor = build_anchor_verify_proof()
    delete = build_retention_delete_proof()
    restore = build_restore_drill_proof()

    assert anchor["incremental verify"] is True
    assert anchor["sensitive reveal/export"] is False
    assert delete["Delete executed"] is False
    assert delete["Legal Hold"] is True
    assert restore["Restore"] == "restore_to_new_target_only"
    assert restore["no plaintext secret"] is True
    assert restore["no internal path"] is True
