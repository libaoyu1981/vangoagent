"""P28 Compliance/Policy/Audit/Retention service proof.

This service exposes local DTO composition only; it does not register routes
and does not execute delete, restore, policy enforce or sensitive reveal/export.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.compliance import (
    COMPLIANCE_UI_FAKE_CAPABILITY_ALLOWED,
    POLICY_ENFORCE_ALLOWED,
    R4_DELETE_RESTORE_ALLOWED,
    RESTORE_IN_PLACE_ALLOWED,
    SENSITIVE_EXPORT_ALLOWED,
    AuditAnchorVerification,
    BackupRestoreEvidence,
    CompliancePosture,
    DeleteDryRunImpact,
    PolicyRecord,
)


@dataclass(frozen=True)
class ComplianceProofService:
    posture: CompliancePosture
    policy: PolicyRecord
    anchor: AuditAnchorVerification
    delete_dry_run: DeleteDryRunImpact
    restore_evidence: BackupRestoreEvidence

    def public(self) -> dict[str, Any]:
        return {
            "posture": self.posture.public(),
            "policy": self.policy.public(),
            "audit_anchor": self.anchor.public(),
            "delete": self.delete_dry_run.public(),
            "restore": self.restore_evidence.public(),
            "sensitive reveal/export": SENSITIVE_EXPORT_ALLOWED,
            "policy_enforce_allowed": POLICY_ENFORCE_ALLOWED,
            "r4_delete_restore_allowed": R4_DELETE_RESTORE_ALLOWED,
            "restore_in_place_allowed": RESTORE_IN_PLACE_ALLOWED,
            "compliance UI fake capability": COMPLIANCE_UI_FAKE_CAPABILITY_ALLOWED,
        }


assert SENSITIVE_EXPORT_ALLOWED is False
assert POLICY_ENFORCE_ALLOWED is False
assert R4_DELETE_RESTORE_ALLOWED is False
assert RESTORE_IN_PLACE_ALLOWED is False
assert COMPLIANCE_UI_FAKE_CAPABILITY_ALLOWED is False
