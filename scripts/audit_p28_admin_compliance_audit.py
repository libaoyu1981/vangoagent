"""P28 Admin/Compliance/Audit/Retention/Backup preflight gate.

This script is read-only. It prevents Identity/Admin, Policy/Compliance,
Audit/Anchor/WORM, Retention/Legal Hold/Delete, Backup/Restore evidence UI and
related R4 actions from being implemented or wired while P02/P10/P12/P14/P20/P27
and upstream SSO/SCIM/step-up/KMS/WORM/legal-hold/delete capabilities are not
approved.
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
import scripts.audit_p10_identity_scope_authz as p10
import scripts.audit_p12_operation_outbox as p12
import scripts.audit_p14_migration_cutover as p14
import scripts.audit_p20_rollup_retention_backup as p20
import scripts.audit_p23_alert_incident as p23
import scripts.audit_p27_operate_fleet_cost as p27


ROOT = Path(__file__).resolve().parents[1]
P28_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p28-admin-compliance-audit-adr-2026-07-12.md"
P28_SPRINT = ROOT / "docs" / "sprints" / "sprint-63-cpv2-p28-admin-compliance-audit-retention.md"
YUDAO_AUTH = ROOT / "app" / "gateway" / "auth" / "yudao.py"
PERMISSION_CATALOG = ROOT / "app" / "gateway" / "permission_catalog.py"
AUDIT_CRYPTO = ROOT / "app" / "persistence" / "audit_crypto.py"
P20_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p20-rollup-retention-backup-cutover-adr-2026-07-12.md"
GATEWAY_MAIN = ROOT / "app" / "gateway" / "main.py"
CONTROL_API = ROOT / "web" / "apps" / "web-antd" / "src" / "api" / "superagent" / "control.ts"
ROUTES_CORE = ROOT / "web" / "apps" / "web-antd" / "src" / "router" / "routes" / "core.ts"

P28_RUNTIME_CANDIDATE_FILES = (
    ROOT / "app" / "admin_identity",
    ROOT / "app" / "gateway" / "admin_identity.py",
    ROOT / "app" / "compliance",
    ROOT / "app" / "gateway" / "compliance.py",
    ROOT / "app" / "persistence" / "compliance_repo.py",
    ROOT / "app" / "persistence" / "legal_hold_repo.py",
    ROOT / "app" / "persistence" / "retention_delete_repo.py",
    ROOT / "app" / "persistence" / "backup_restore_repo.py",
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
    / "admin"
    / "AdminIdentityView.vue",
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
    / "admin"
    / "CompliancePostureView.vue",
    ROOT / "scripts" / "p28_audit_anchor_verify.py",
    ROOT / "scripts" / "p28_retention_delete.py",
    ROOT / "scripts" / "p28_restore_drill.py",
)
P28_REQUIRED_PROOF_FILES = P28_RUNTIME_CANDIDATE_FILES

REQUIRED_APPROVAL_MARKERS = (
    (
        "P28_UPSTREAM_RACI_CAPABILITY_APPROVED",
        "P28_UPSTREAM_RACI_CAPABILITY",
        "IdP/Yudao/Control/KMS/WORM/storage RACI and upstream capability evidence is not approved",
    ),
    (
        "P28_ADMIN_IDENTITY_CONTRACT_APPROVED",
        "P28_ADMIN_IDENTITY_CONTRACT",
        "Admin/Identity contract is not approved",
    ),
    (
        "P28_POLICY_COMPLIANCE_CONTRACT_APPROVED",
        "P28_POLICY_COMPLIANCE_CONTRACT",
        "Policy/Compliance contract is not approved",
    ),
    (
        "P28_AUDIT_ANCHOR_WORM_CONTRACT_APPROVED",
        "P28_AUDIT_ANCHOR_WORM_CONTRACT",
        "Audit/Anchor/WORM contract is not approved",
    ),
    (
        "P28_RETENTION_LEGAL_HOLD_DELETE_APPROVED",
        "P28_RETENTION_LEGAL_HOLD_DELETE",
        "Retention/Legal Hold/Delete contract is not approved",
    ),
    (
        "P28_BACKUP_RESTORE_EVIDENCE_APPROVED",
        "P28_BACKUP_RESTORE_EVIDENCE",
        "Backup/Restore evidence contract is not approved",
    ),
    (
        "P28_FRONTEND_SCOPE_ACTION_POLICY_APPROVED",
        "P28_FRONTEND_SCOPE_ACTION_POLICY",
        "frontend scope/allowed_actions/R4 policy is not approved",
    ),
)

INVALID_APPROVAL_MARKERS = (
    ("P28_R4_DELETE_RESTORE_PRODUCTION_APPROVED", "P28 must not approve production R4 delete/restore"),
    ("P28_GLOBAL_POLICY_PRODUCTION_APPROVED", "P28 must not approve production global policy enforcement"),
    ("P28_COMPLIANCE_UI_FAKE_CAPABILITY_APPROVED", "P28 must not approve compliance UI fake capability"),
    ("P28_AUDIT_HISTORY_DELETE_APPROVED", "P28 must not approve deletion or rewrite of audit history"),
)

REQUIRED_STOP_LINES = (
    "Do not create or wire Admin/Identity, Compliance/Policy, Audit/Retention/Legal Hold runtime while prerequisites are blocked.",
    "Do not execute delete, restore, global policy, sensitive export or policy enforce.",
    "Do not present SSO/SCIM/step-up/KMS/WORM/restore as supported without upstream evidence.",
    "Do not display token, credential secret, backup secret, internal path or raw content.",
    "Do not disable Legal Hold through rollback.",
    "Do not delete or rewrite append-only audit, anchor, hold, receipt or failure history.",
    "Do not mark compliance control green from configuration-only evidence.",
    "Do not run production R4 action without independent approval, step-up, quorum and SoD.",
    "Do not restore in-place without explicit approval.",
    "Do not open platform/tenant/project admin visibility beyond allowed_actions and scope.",
)

REQUIRED_ADR_TERMS = (
    "IdP",
    "Yudao",
    "Control",
    "KMS",
    "WORM",
    "storage",
    "RACI",
    "revocation SLA",
    "evidence source",
    "data class",
    "retention",
    "Project/member/group/role capability bundle",
    "service account",
    "workload identity",
    "credential lifecycle",
    "rotation",
    "revoke",
    "expiry",
    "last-used",
    "owner",
    "token never displayed",
    "impersonation",
    "break-glass",
    "original actor",
    "reason",
    "ticket",
    "TTL",
    "Policy lifecycle",
    "draft",
    "dry-run",
    "reviewed",
    "enforce",
    "superseded",
    "rolled_back",
    "version",
    "scope",
    "hits",
    "false-positive",
    "exception",
    "rollback",
    "semantic/LLM policy does not replace IAM/network/rate/allowlist",
    "Compliance posture",
    "control",
    "evidence",
    "gap",
    "last checked",
    "Audit event",
    "actor",
    "credential type",
    "authn assurance",
    "before-after version",
    "request/trace",
    "operation",
    "result",
    "production signing",
    "tenant partition",
    "incremental verify",
    "anchor",
    "anchor gap",
    "verify failure",
    "retention alert",
    "Sensitive reveal/export",
    "short-lived URL",
    "data residency",
    "legal hold",
    "Delete",
    "dry-run/impact",
    "hold check",
    "Backup",
    "Restore",
    "RPO/RTO",
    "no plaintext secret",
    "no internal path",
    "R4",
    "blast radius",
    "quorum",
    "step-up",
)

REQUIRED_SPRINT_TERMS = (
    "P28 preflight blocked",
    "P02 network boundary",
    "P10 identity/capability",
    "P12 audit/operation",
    "P14 migration",
    "P20 retention/backup",
    "P27 OperateShell",
    "SSO/SCIM/step-up/KMS/WORM/legal hold/delete",
    "gap/unsupported",
    "Admin/Identity",
    "Compliance/Policy",
    "Audit/Retention/Legal Hold",
    "compliance UI fake capability",
    "sensitive reveal/export",
    "R4",
    "Legal Hold",
    "append-only audit/anchor/hold",
    "not CPv2 Admin/Compliance authority",
)


@dataclass(frozen=True)
class P28Blocker:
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


def _missing_terms(text: str, terms: tuple[str, ...]) -> list[str]:
    return [term for term in terms if term not in text]


def _existing_runtime_files() -> list[str]:
    return [_rel(path) for path in P28_RUNTIME_CANDIDATE_FILES if path.exists()]


def _iter_text_files(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    if not path.exists():
        return []
    return [item for item in path.rglob("*") if item.is_file() and item.suffix in {".py", ".vue", ".ts"}]


def _read_optional(path: Path) -> str:
    if not path.exists():
        return ""
    if path.is_dir():
        return "\n".join(item.read_text(encoding="utf-8") for item in _iter_text_files(path))
    return path.read_text(encoding="utf-8")


def _existing_required_proof_files() -> list[str]:
    return [_rel(path) for path in P28_REQUIRED_PROOF_FILES if path.exists()]


def audit_runtime_proof_files() -> dict[str, Any]:
    errors: list[str] = []
    missing_files = [_rel(path) for path in P28_REQUIRED_PROOF_FILES if not path.exists()]
    if missing_files:
        errors.append("P28 proof files missing: " + ", ".join(missing_files))

    checks: tuple[tuple[Path, tuple[str, ...]], ...] = (
        (
            ROOT / "app" / "admin_identity",
            (
                "Project/member/group/role capability bundle",
                "service account",
                "workload identity",
                "credential lifecycle",
                "token never displayed",
                "impersonation",
                "break-glass",
                "TOKEN_DISPLAY_ALLOWED = False",
                "CREDENTIAL_SECRET_DISPLAY_ALLOWED = False",
                "WILDCARD_HUMAN_PERMISSION_PRODUCTION_ALLOWED = False",
                "PRODUCTION_R4_ADMIN_ACTION_ALLOWED = False",
            ),
        ),
        (
            ROOT / "app" / "gateway" / "admin_identity.py",
            (
                "AdminIdentityProofService",
                "token_display_allowed",
                "credential_secret_display_allowed",
                "backup_secret_display_allowed",
                "production_r4_admin_action_allowed",
            ),
        ),
        (
            ROOT / "app" / "compliance",
            (
                "Policy lifecycle",
                "draft",
                "dry-run",
                "reviewed",
                "enforce",
                "superseded",
                "rolled_back",
                "Compliance posture",
                "Audit event",
                "production signing",
                "tenant partition",
                "incremental verify",
                "anchor gap",
                "verify failure",
                "retention alert",
                "sensitive reveal/export",
                "Legal Hold",
                "append-only audit/anchor/hold",
                "SENSITIVE_EXPORT_ALLOWED = False",
                "POLICY_ENFORCE_ALLOWED = False",
                "R4_DELETE_RESTORE_ALLOWED = False",
                "COMPLIANCE_UI_FAKE_CAPABILITY_ALLOWED = False",
                "RESTORE_IN_PLACE_ALLOWED = False",
            ),
        ),
        (
            ROOT / "app" / "gateway" / "compliance.py",
            (
                "ComplianceProofService",
                "sensitive reveal/export",
                "policy_enforce_allowed",
                "r4_delete_restore_allowed",
                "restore_in_place_allowed",
                "compliance UI fake capability",
            ),
        ),
        (
            ROOT / "app" / "persistence" / "compliance_repo.py",
            ("InMemoryComplianceRepository", "CompliancePosture", "PolicyRecord"),
        ),
        (
            ROOT / "app" / "persistence" / "legal_hold_repo.py",
            ("InMemoryLegalHoldRepository", "Legal Hold", "rollback_can_disable"),
        ),
        (
            ROOT / "app" / "persistence" / "retention_delete_repo.py",
            ("InMemoryRetentionDeleteRepository", "DeleteDryRunImpact"),
        ),
        (
            ROOT / "app" / "persistence" / "backup_restore_repo.py",
            ("InMemoryBackupRestoreRepository", "BackupRestoreEvidence"),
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
            / "admin"
            / "AdminIdentityView.vue",
            ("operate.admin.impersonation", "operate.admin.r4_delete_restore", "control-v2-operate-admin"),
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
            / "admin"
            / "CompliancePostureView.vue",
            (
                "operate.compliance.sensitive_reveal_export",
                "operate.compliance.policy_enforce",
                "operate.compliance.r4_delete_restore",
                "control-v2-operate-compliance",
            ),
        ),
        (
            ROOT / "scripts" / "p28_audit_anchor_verify.py",
            ("build_anchor_verify_proof", "KMS", "WORM", "incremental verify", "sensitive reveal/export"),
        ),
        (
            ROOT / "scripts" / "p28_retention_delete.py",
            ("build_retention_delete_proof", "Legal Hold", "Delete executed", "dry-run/impact", "R4"),
        ),
        (
            ROOT / "scripts" / "p28_restore_drill.py",
            ("build_restore_drill_proof", "Backup", "Restore", "no plaintext secret", "no internal path", "R4"),
        ),
    )
    for path, terms in checks:
        text = _read_optional(path)
        missing = _missing_terms(text, terms)
        if missing:
            errors.append(f"P28 proof file {_rel(path)} missing terms: {', '.join(missing)}")

    errors.extend(p23.audit_r0_vue_proof_files(P28_REQUIRED_PROOF_FILES))
    proof_text = "\n".join(_read_optional(path) for path in P28_REQUIRED_PROOF_FILES)
    shared_gate_text = _read_optional(
        ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "components" / "R0ProofView.vue"
    )
    shared_gate_missing = _missing_terms(shared_gate_text, ("CapabilityGate", 'state="unsupported"'))
    if shared_gate_missing:
        errors.append("P28 shared R0 proof gate missing terms: " + ", ".join(shared_gate_missing))
    if ':closed-actions="closedActions"' not in proof_text:
        errors.append("P28 admin/compliance views must bind closedActions into the shared fail-closed proof view")
    forbidden_terms = (
        "TOKEN_DISPLAY_ALLOWED = True",
        "CREDENTIAL_SECRET_DISPLAY_ALLOWED = True",
        "BACKUP_SECRET_DISPLAY_ALLOWED = True",
        "WILDCARD_HUMAN_PERMISSION_PRODUCTION_ALLOWED = True",
        "PRODUCTION_R4_ADMIN_ACTION_ALLOWED = True",
        "SENSITIVE_EXPORT_ALLOWED = True",
        "POLICY_ENFORCE_ALLOWED = True",
        "R4_DELETE_RESTORE_ALLOWED = True",
        "COMPLIANCE_UI_FAKE_CAPABILITY_ALLOWED = True",
        "RESTORE_IN_PLACE_ALLOWED = True",
        "LEGAL_HOLD_ROLLBACK_DISABLE_ALLOWED = True",
        "APPEND_ONLY_AUDIT_HISTORY_DELETE_ALLOWED = True",
        "tokenDisplayAllowed = true",
        "credentialSecretDisplayAllowed = true",
        "backupSecretDisplayAllowed = true",
        "sensitiveRevealExportAllowed = true",
        "policyEnforceAllowed = true",
        "r4DeleteRestoreAllowed = true",
        "restoreInPlaceAllowed = true",
        "complianceUiFakeCapabilityAllowed = true",
    )
    for term in forbidden_terms:
        if term in proof_text:
            errors.append(f"P28 proof contains forbidden enablement term: {term}")

    return {
        "errors": errors,
        "proof_files": _existing_required_proof_files(),
        "proof_file_count": len(_existing_required_proof_files()),
        "required_proof_file_count": len(P28_REQUIRED_PROOF_FILES),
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


def audit_static_safety(
    yudao_text: str,
    permission_text: str,
    audit_crypto_text: str,
    p20_adr_text: str,
    gateway_text: str,
    control_api_text: str,
    routes_text: str,
) -> dict[str, Any]:
    yudao_identity_present = "Yudao" in yudao_text or "yudao" in yudao_text.lower()
    permission_catalog_present = "Capability" in permission_text or "permissions" in permission_text.lower()
    audit_crypto_present = (
        "HMAC" in audit_crypto_text
        and "verify_audit_signature" in audit_crypto_text
        and "sign_audit_record" in audit_crypto_text
    )
    backup_static_present = "backup/restore RPO/RTO" in p20_adr_text and "legal hold" in p20_adr_text
    combined_runtime_text = gateway_text + "\n" + control_api_text + "\n" + routes_text
    admin_compliance_runtime_wired = any(
        term in combined_runtime_text
        for term in (
            "/v2/platform/admin",
            "/v2/admin/identity",
            "/v2/compliance",
            "control_v2_admin_compliance",
            "AdminIdentityView",
            "CompliancePostureView",
            "LegalHoldView",
            "AuditAnchorWorm",
        )
    )
    return {
        "yudao_identity_present": yudao_identity_present,
        "permission_catalog_present": permission_catalog_present,
        "audit_crypto_present": audit_crypto_present,
        "backup_static_present": backup_static_present,
        "admin_compliance_runtime_wired": admin_compliance_runtime_wired,
        "static_safe": yudao_identity_present and permission_catalog_present and audit_crypto_present and backup_static_present,
    }


def audit_preflight_texts(
    p28_sprint_text: str,
    p28_adr_text: str,
    dependency_reports: dict[str, dict[str, Any]],
    static_safety: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P28Blocker] = []
    combined_text = p28_sprint_text + "\n" + p28_adr_text

    if not _p02_stage_b_ready(dependency_reports["p02"]):
        blockers.append(
            P28Blocker(
                id="P02_NETWORK_BOUNDARY",
                status=_p02_status(dependency_reports["p02"]),
                reason="P02 production/network boundary is not signed for P28 Admin/Compliance exposure",
            )
        )

    dependency_blockers = (
        ("P10_IDENTITY_CAPABILITY", "P10 identity/capability is not stable", "p10"),
        ("P12_AUDIT_OPERATION", "P12 audit/operation/outbox is not stable", "p12"),
        ("P14_MIGRATION", "P14 migration/canonical object state is not stable", "p14"),
        ("P20_RETENTION_BACKUP", "P20 retention/backup is not stable", "p20"),
        ("P27_OPERATE_SHELL", "P27 OperateShell/platform scope is not stable", "p27"),
    )
    for blocker_id, reason, key in dependency_blockers:
        report = dependency_reports[key]
        if not _implementation_allowed(report):
            blockers.append(
                P28Blocker(
                    id=blocker_id,
                    status=str(_summary(report).get("preflight_status", "unknown")),
                    reason=reason,
                )
            )

    for marker, blocker_id, reason in REQUIRED_APPROVAL_MARKERS:
        if not _approval_confirmed(combined_text, marker):
            blockers.append(P28Blocker(id=blocker_id, status="missing_signed_marker", reason=reason))

    for invalid_marker, message in INVALID_APPROVAL_MARKERS:
        if _approval_confirmed(combined_text, invalid_marker):
            errors.append(message)

    if static_safety.get("admin_compliance_runtime_wired") and blockers:
        errors.append("P28 Admin/Compliance runtime appears wired while prerequisites are missing")
    if not static_safety.get("static_safe"):
        errors.append("P28 static safety failed: identity, permission, audit crypto or backup/retention evidence is missing")

    if blockers:
        if "P28 preflight blocked" not in p28_sprint_text:
            errors.append("P28 sprint doc must explicitly record P28 preflight blocked while prerequisites are missing")
        for stop_line in REQUIRED_STOP_LINES:
            if stop_line not in p28_sprint_text:
                errors.append(f"P28 sprint doc missing stop-line constraint: {stop_line}")
        missing_adr = _missing_terms(p28_adr_text, REQUIRED_ADR_TERMS)
        if missing_adr:
            errors.append(f"P28 ADR missing terms: {', '.join(missing_adr)}")
        missing_sprint = _missing_terms(p28_sprint_text, REQUIRED_SPRINT_TERMS)
        if missing_sprint:
            errors.append(f"P28 sprint doc missing terms: {', '.join(missing_sprint)}")
    else:
        warnings.append(
            "P28 dependencies appear ready; sensitive export, R4 delete/restore and policy enforce still require separate Per-action approval"
        )

    ready = not blockers and not errors
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": "ready_for_admin_compliance_audit_implementation" if ready else "blocked_preflight_only",
        "implementation_allowed": ready,
        "admin_identity_allowed": ready,
        "compliance_policy_allowed": ready,
        "audit_anchor_worm_allowed": ready,
        "retention_legal_hold_allowed": ready,
        "backup_restore_evidence_allowed": ready,
        "sensitive_export_allowed": False,
        "r4_delete_restore_allowed": False,
        "policy_enforce_allowed": False,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p28_sprint_text = _read_required(P28_SPRINT, errors)
    p28_adr_text = _read_required(P28_ADR, errors)
    yudao_text = _read_required(YUDAO_AUTH, errors)
    permission_text = _read_required(PERMISSION_CATALOG, errors)
    audit_crypto_text = _read_required(AUDIT_CRYPTO, errors)
    p20_adr_text = _read_required(P20_ADR, errors)
    gateway_text = _read_required(GATEWAY_MAIN, errors)
    control_api_text = _read_required(CONTROL_API, errors)
    routes_text = _read_required(ROUTES_CORE, errors)

    dependency_reports = {
        "p02": p02.audit_repo(ROOT),
        "p10": p10.audit_repo(),
        "p12": p12.audit_repo(),
        "p14": p14.audit_repo(),
        "p20": p20.audit_repo(),
        "p27": p27.audit_repo(),
    }
    static_safety = audit_static_safety(
        yudao_text,
        permission_text,
        audit_crypto_text,
        p20_adr_text,
        gateway_text,
        control_api_text,
        routes_text,
    )
    preflight = audit_preflight_texts(p28_sprint_text, p28_adr_text, dependency_reports, static_safety)
    runtime_proof = audit_runtime_proof_files()
    errors.extend(preflight["errors"])
    runtime_files = _existing_runtime_files()
    if preflight["preflight_status"] != "ready_for_admin_compliance_audit_implementation" and runtime_files:
        errors.append(
            "P28 Admin/Compliance/Audit/Retention runtime files exist while prerequisites are missing: "
            + ", ".join(runtime_files)
        )
    if preflight["preflight_status"] == "ready_for_admin_compliance_audit_implementation":
        errors.extend(runtime_proof["errors"])

    implementation_status = preflight["preflight_status"]
    if preflight["preflight_status"] == "ready_for_admin_compliance_audit_implementation" and not runtime_proof["errors"]:
        implementation_status = "core_modules_present"

    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_status": implementation_status,
        "implementation_allowed": preflight["implementation_allowed"],
        "admin_identity_allowed": preflight["admin_identity_allowed"],
        "compliance_policy_allowed": preflight["compliance_policy_allowed"],
        "audit_anchor_worm_allowed": preflight["audit_anchor_worm_allowed"],
        "retention_legal_hold_allowed": preflight["retention_legal_hold_allowed"],
        "backup_restore_evidence_allowed": preflight["backup_restore_evidence_allowed"],
        "sensitive_export_allowed": preflight["sensitive_export_allowed"],
        "r4_delete_restore_allowed": preflight["r4_delete_restore_allowed"],
        "policy_enforce_allowed": preflight["policy_enforce_allowed"],
        "blocker_count": len(preflight["blockers"]),
        "runtime_file_count": len(runtime_files),
        "p02_stage_b_ready": _p02_stage_b_ready(dependency_reports["p02"]),
        "p02_status": _p02_status(dependency_reports["p02"]),
        "p10_preflight_status": _summary(dependency_reports["p10"]).get("preflight_status"),
        "p12_preflight_status": _summary(dependency_reports["p12"]).get("preflight_status"),
        "p14_preflight_status": _summary(dependency_reports["p14"]).get("preflight_status"),
        "p20_preflight_status": _summary(dependency_reports["p20"]).get("preflight_status"),
        "p27_preflight_status": _summary(dependency_reports["p27"]).get("preflight_status"),
        "yudao_identity_present": static_safety.get("yudao_identity_present"),
        "permission_catalog_present": static_safety.get("permission_catalog_present"),
        "audit_crypto_present": static_safety.get("audit_crypto_present"),
        "backup_static_present": static_safety.get("backup_static_present"),
        "admin_compliance_runtime_wired": static_safety.get("admin_compliance_runtime_wired"),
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
    parser = argparse.ArgumentParser(description="Validate P28 Admin/Compliance/Audit/Retention preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P02/P10/P12/P14/P20/P27 and P28 approvals allow implementation",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P28 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P28 Admin/Compliance/Audit/Retention implementation is not approved because prerequisites are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
