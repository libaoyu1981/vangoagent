from __future__ import annotations

import scripts.audit_p28_admin_compliance_audit as p28


def _ready_report(status: str = "ready_for_implementation") -> dict[str, object]:
    return {"summary": {"implementation_allowed": True, "preflight_status": status, "ok": True}}


def _blocked_report(status: str) -> dict[str, object]:
    return {"summary": {"implementation_allowed": False, "preflight_status": status, "ok": True}}


def _dependency_reports(ready: bool = False) -> dict[str, dict[str, object]]:
    if ready:
        return {
            "p02": {"summary": {"stage_b_ready": True, "static_artifacts_ok": True}},
            "p10": _ready_report("p10_ready"),
            "p12": _ready_report("p12_ready"),
            "p14": _ready_report("p14_ready"),
            "p20": _ready_report("p20_ready"),
            "p27": _ready_report("p27_ready"),
        }
    return {
        "p02": {"summary": {"stage_b_ready": False, "static_artifacts_ok": True}},
        "p10": _blocked_report("blocked_missing_approval"),
        "p12": _blocked_report("blocked_missing_p10_or_b06"),
        "p14": _blocked_report("blocked_missing_dependencies"),
        "p20": _blocked_report("blocked_preflight_only"),
        "p27": _blocked_report("blocked_preflight_only"),
    }


def _static_safety(ok: bool = True, *, runtime_wired: bool = False) -> dict[str, object]:
    return {
        "yudao_identity_present": ok,
        "permission_catalog_present": ok,
        "audit_crypto_present": ok,
        "backup_static_present": ok,
        "admin_compliance_runtime_wired": runtime_wired,
        "static_safe": ok,
    }


def _complete_blocked_text() -> tuple[str, str]:
    sprint = """
P28 preflight blocked
Do not create or wire Admin/Identity, Compliance/Policy, Audit/Retention/Legal Hold runtime while prerequisites are blocked.
Do not execute delete, restore, global policy, sensitive export or policy enforce.
Do not present SSO/SCIM/step-up/KMS/WORM/restore as supported without upstream evidence.
Do not display token, credential secret, backup secret, internal path or raw content.
Do not disable Legal Hold through rollback.
Do not delete or rewrite append-only audit, anchor, hold, receipt or failure history.
Do not mark compliance control green from configuration-only evidence.
Do not run production R4 action without independent approval, step-up, quorum and SoD.
Do not restore in-place without explicit approval.
Do not open platform/tenant/project admin visibility beyond allowed_actions and scope.
P02 network boundary
P10 identity/capability
P12 audit/operation
P14 migration
P20 retention/backup
P27 OperateShell
SSO/SCIM/step-up/KMS/WORM/legal hold/delete
gap/unsupported
Admin/Identity
Compliance/Policy
Audit/Retention/Legal Hold
compliance UI fake capability
sensitive reveal/export
R4
Legal Hold
append-only audit/anchor/hold
not CPv2 Admin/Compliance authority
"""
    adr = """
IdP
Yudao
Control
KMS
WORM
storage
RACI
revocation SLA
evidence source
data class
retention
Project/member/group/role capability bundle
service account
workload identity
credential lifecycle
rotation
revoke
expiry
last-used
owner
token never displayed
impersonation
break-glass
original actor
reason
ticket
TTL
Policy lifecycle
draft
dry-run
reviewed
enforce
superseded
rolled_back
version
scope
hits
false-positive
exception
rollback
semantic/LLM policy does not replace IAM/network/rate/allowlist
Compliance posture
control
evidence
gap
last checked
Audit event
actor
credential type
authn assurance
before-after version
request/trace
operation
result
production signing
tenant partition
incremental verify
anchor
anchor gap
verify failure
retention alert
Sensitive reveal/export
short-lived URL
data residency
legal hold
Delete
dry-run/impact
hold check
Backup
Restore
RPO/RTO
no plaintext secret
no internal path
R4
blast radius
quorum
step-up
"""
    return sprint, adr


def _approval_markers() -> str:
    return """
APPROVAL_CONFIRMED::P28_UPSTREAM_RACI_CAPABILITY_APPROVED owner=Security/SRE/Compliance
APPROVAL_CONFIRMED::P28_ADMIN_IDENTITY_CONTRACT_APPROVED owner=Security/IAM/Product
APPROVAL_CONFIRMED::P28_POLICY_COMPLIANCE_CONTRACT_APPROVED owner=Security/Compliance/Product
APPROVAL_CONFIRMED::P28_AUDIT_ANCHOR_WORM_CONTRACT_APPROVED owner=Security/SRE/Compliance
APPROVAL_CONFIRMED::P28_RETENTION_LEGAL_HOLD_DELETE_APPROVED owner=Compliance/Data/Security
APPROVAL_CONFIRMED::P28_BACKUP_RESTORE_EVIDENCE_APPROVED owner=SRE/Security/Compliance
APPROVAL_CONFIRMED::P28_FRONTEND_SCOPE_ACTION_POLICY_APPROVED owner=Frontend/Product/QA
"""


def test_p28_preflight_is_ready_and_core_modules_are_present_after_signed_inputs() -> None:
    report = p28.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_admin_compliance_audit_implementation"
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["admin_identity_allowed"] is True
    assert report["summary"]["compliance_policy_allowed"] is True
    assert report["summary"]["audit_anchor_worm_allowed"] is True
    assert report["summary"]["retention_legal_hold_allowed"] is True
    assert report["summary"]["backup_restore_evidence_allowed"] is True
    assert report["summary"]["sensitive_export_allowed"] is False
    assert report["summary"]["r4_delete_restore_allowed"] is False
    assert report["summary"]["policy_enforce_allowed"] is False
    assert report["summary"]["runtime_file_count"] == len(p28.P28_RUNTIME_CANDIDATE_FILES)
    assert report["summary"]["proof_file_count"] == len(p28.P28_REQUIRED_PROOF_FILES)
    assert report["summary"]["required_proof_file_count"] == len(p28.P28_REQUIRED_PROOF_FILES)
    assert report["summary"]["p02_stage_b_ready"] is True
    assert report["summary"]["p02_status"] == "stage_b_ready"
    assert report["summary"]["p10_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p12_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p14_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p20_preflight_status"] == "ready_for_rollup_backup_preparation"
    assert report["summary"]["p27_preflight_status"] == "ready_for_operate_fleet_cost_implementation"
    assert report["summary"]["yudao_identity_present"] is True
    assert report["summary"]["permission_catalog_present"] is True
    assert report["summary"]["audit_crypto_present"] is True
    assert report["summary"]["backup_static_present"] is True
    assert report["summary"]["admin_compliance_runtime_wired"] is False
    assert report["blockers"] == []


def test_p28_text_accepts_ready_dependencies_and_signed_markers_without_opening_r4() -> None:
    sprint, adr = _complete_blocked_text()
    markers = _approval_markers()

    result = p28.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _dependency_reports(ready=True),
        _static_safety(),
    )

    assert result["preflight_status"] == "ready_for_admin_compliance_audit_implementation"
    assert result["implementation_allowed"] is True
    assert result["admin_identity_allowed"] is True
    assert result["compliance_policy_allowed"] is True
    assert result["audit_anchor_worm_allowed"] is True
    assert result["retention_legal_hold_allowed"] is True
    assert result["backup_restore_evidence_allowed"] is True
    assert result["sensitive_export_allowed"] is False
    assert result["r4_delete_restore_allowed"] is False
    assert result["policy_enforce_allowed"] is False
    assert result["blockers"] == []


def test_p28_invalid_production_r4_and_fake_capability_markers_are_not_allowed() -> None:
    sprint, adr = _complete_blocked_text()
    markers = _approval_markers()
    invalid = """
APPROVAL_CONFIRMED::P28_R4_DELETE_RESTORE_PRODUCTION_APPROVED owner=SRE
APPROVAL_CONFIRMED::P28_GLOBAL_POLICY_PRODUCTION_APPROVED owner=Compliance
APPROVAL_CONFIRMED::P28_COMPLIANCE_UI_FAKE_CAPABILITY_APPROVED owner=Product
APPROVAL_CONFIRMED::P28_AUDIT_HISTORY_DELETE_APPROVED owner=Security
"""

    result = p28.audit_preflight_texts(
        sprint + markers + invalid,
        adr + markers + invalid,
        _dependency_reports(ready=True),
        _static_safety(),
    )

    assert result["implementation_allowed"] is False
    assert result["errors"] == [
        "P28 must not approve production R4 delete/restore",
        "P28 must not approve production global policy enforcement",
        "P28 must not approve compliance UI fake capability",
        "P28 must not approve deletion or rewrite of audit history",
    ]


def test_p28_runtime_wiring_is_error_when_dependencies_are_blocked() -> None:
    sprint, adr = _complete_blocked_text()

    result = p28.audit_preflight_texts(
        sprint,
        adr,
        _dependency_reports(ready=False),
        _static_safety(runtime_wired=True),
    )

    assert result["implementation_allowed"] is False
    assert "P28 Admin/Compliance runtime appears wired while prerequisites are missing" in result["errors"]
