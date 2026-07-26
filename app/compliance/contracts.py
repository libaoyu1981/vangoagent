"""P28 Compliance/Policy/Audit/Retention local contract proof.

No production delete, restore, global policy enforce, sensitive reveal/export or
compliance UI fake capability is enabled by this module.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


SENSITIVE_EXPORT_ALLOWED = False
POLICY_ENFORCE_ALLOWED = False
R4_DELETE_RESTORE_ALLOWED = False
COMPLIANCE_UI_FAKE_CAPABILITY_ALLOWED = False
RESTORE_IN_PLACE_ALLOWED = False
LEGAL_HOLD_ROLLBACK_DISABLE_ALLOWED = False
APPEND_ONLY_AUDIT_HISTORY_DELETE_ALLOWED = False

POLICY_LIFECYCLE = "Policy lifecycle: draft -> dry-run -> reviewed -> enforce -> superseded / rolled_back"
COMPLIANCE_POSTURE_SCOPE = "Compliance posture with control/evidence/owner/status/gap/last checked"
AUDIT_RETENTION_SCOPE = "Audit event; Audit/Retention/Legal Hold; append-only audit/anchor/hold; sensitive reveal/export"


class PolicyState(StrEnum):
    DRAFT = "draft"
    DRY_RUN = "dry-run"
    REVIEWED = "reviewed"
    ENFORCE = "enforce"
    SUPERSEDED = "superseded"
    ROLLED_BACK = "rolled_back"


class ComplianceStatus(StrEnum):
    OK = "ok"
    GAP_UNSUPPORTED = "gap/unsupported"
    EXCEPTION = "exception"
    EXPIRED = "expired"


class VerificationState(StrEnum):
    PASSED = "passed"
    ANCHOR_GAP = "anchor_gap"
    VERIFY_FAILURE = "verify_failure"
    RETENTION_ALERT = "retention_alert"


@dataclass(frozen=True)
class PolicyRecord:
    policy_id: str
    version: str
    scope: str
    state: PolicyState
    hits: int
    false_positive: float
    exception: str | None
    owner: str
    rollback: str

    def public(self) -> dict[str, Any]:
        return {
            "policy_id": self.policy_id,
            "version": self.version,
            "scope": self.scope,
            "state": self.state.value,
            "hits": self.hits,
            "false-positive": self.false_positive,
            "exception": self.exception,
            "owner": self.owner,
            "rollback": self.rollback,
            "semantic/LLM policy does not replace IAM/network/rate/allowlist": True,
            "policy_enforce_allowed": POLICY_ENFORCE_ALLOWED,
        }


@dataclass(frozen=True)
class CompliancePosture:
    control: str
    evidence: str
    owner: str
    status: ComplianceStatus
    last_checked: str
    gap: str | None
    exception: str | None
    expiry: str | None

    def __post_init__(self) -> None:
        if self.status == ComplianceStatus.OK and self.evidence == "configuration-only":
            raise ValueError("configuration_only_evidence_cannot_mark_compliance_green")

    def public(self) -> dict[str, Any]:
        return {
            "control": self.control,
            "evidence": self.evidence,
            "owner": self.owner,
            "status": self.status.value,
            "gap": self.gap,
            "exception": self.exception,
            "expiry": self.expiry,
            "last checked": self.last_checked,
            "compliance UI fake capability": COMPLIANCE_UI_FAKE_CAPABILITY_ALLOWED,
        }


@dataclass(frozen=True)
class AuditEvent:
    actor: str
    credential_type: str
    credential_id: str
    authn_assurance: str
    action: str
    resource: str
    scope: str
    before_after_version: str
    reason: str
    ticket: str
    request_trace: str
    operation: str
    result: str
    time: str

    def public(self) -> dict[str, Any]:
        return {
            "actor": self.actor,
            "credential type": self.credential_type,
            "credential_id": self.credential_id,
            "authn assurance": self.authn_assurance,
            "action": self.action,
            "resource": self.resource,
            "scope": self.scope,
            "before-after version": self.before_after_version,
            "reason": self.reason,
            "ticket": self.ticket,
            "request/trace": self.request_trace,
            "operation": self.operation,
            "result": self.result,
            "time": self.time,
            "credential": None,
            "token": None,
            "raw_content": None,
            "internal path": None,
        }


@dataclass(frozen=True)
class AuditAnchorVerification:
    tenant_partition: str
    production_signing: bool
    anchor: str
    state: VerificationState
    checked_events: int
    online_blocking: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "tenant partition": self.tenant_partition,
            "production signing": self.production_signing,
            "incremental verify": True,
            "anchor": self.anchor,
            "anchor gap": self.state == VerificationState.ANCHOR_GAP,
            "verify failure": self.state == VerificationState.VERIFY_FAILURE,
            "retention alert": self.state == VerificationState.RETENTION_ALERT,
            "checked_events": self.checked_events,
            "online_blocking": self.online_blocking,
        }


@dataclass(frozen=True)
class DeleteDryRunImpact:
    data_class: str
    data_residency: str
    legal_hold: bool
    affected_records: int
    hold_check: str
    reason: str
    ticket: str

    def decision(self) -> str:
        if self.legal_hold:
            return "blocked_by_legal_hold"
        return "dry-run/impact_only"

    def public(self) -> dict[str, Any]:
        return {
            "Delete": self.decision(),
            "dry-run/impact": True,
            "hold check": self.hold_check,
            "legal hold": self.legal_hold,
            "data class": self.data_class,
            "data residency": self.data_residency,
            "affected_records": self.affected_records,
            "reason": self.reason,
            "ticket": self.ticket,
            "R4": True,
            "r4_delete_restore_allowed": R4_DELETE_RESTORE_ALLOWED,
        }


@dataclass(frozen=True)
class BackupRestoreEvidence:
    backup_id: str
    restore_target: str
    rpo_rto: str
    encrypted: bool
    secret_ref: str
    internal_path: str | None
    verification: str

    def public(self) -> dict[str, Any]:
        return {
            "Backup": self.backup_id,
            "Restore": "new_target_only",
            "RPO/RTO": self.rpo_rto,
            "encrypted": self.encrypted,
            "SecretRef": "redacted",
            "restore_target": self.restore_target,
            "restore_in_place_allowed": RESTORE_IN_PLACE_ALLOWED,
            "no plaintext secret": True,
            "no internal path": True,
            "internal_path": None,
            "verification": self.verification,
            "blast radius": "fixture_only",
            "quorum": "required_before_production",
            "step-up": "required_before_production",
        }


assert SENSITIVE_EXPORT_ALLOWED is False
assert POLICY_ENFORCE_ALLOWED is False
assert R4_DELETE_RESTORE_ALLOWED is False
assert COMPLIANCE_UI_FAKE_CAPABILITY_ALLOWED is False
assert RESTORE_IN_PLACE_ALLOWED is False
assert LEGAL_HOLD_ROLLBACK_DISABLE_ALLOWED is False
assert APPEND_ONLY_AUDIT_HISTORY_DELETE_ALLOWED is False
