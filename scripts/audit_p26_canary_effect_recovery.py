"""P26 Canary/Effect/Recovery preflight gate.

This script is read-only. It prevents canary, shadow replay, traffic rollback,
compensation workers, irreversible handling and recovery verification runtime
before P12/P20/P24/P25 and P26 approvals are ready.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import scripts.audit_p12_operation_outbox as p12
import scripts.audit_p20_rollup_retention_backup as p20
import scripts.audit_p23_alert_incident as p23
import scripts.audit_p24_evaluation_models as p24
import scripts.audit_p25_release_traffic as p25


ROOT = Path(__file__).resolve().parents[1]
P26_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p26-canary-effect-recovery-adr-2026-07-12.md"
P26_SPRINT = ROOT / "docs" / "sprints" / "sprint-61-cpv2-p26-canary-effect-recovery.md"
P12_SCRIPT = ROOT / "scripts" / "audit_p12_operation_outbox.py"
P25_SPRINT = ROOT / "docs" / "sprints" / "sprint-60-cpv2-p25-release-traffic-foundation.md"
P00_THREAT = ROOT / "docs" / "security" / "superagent-control-plane-v2-p00-threat-model-2026-07-11.md"
RAG_KNOWLEDGE_REGISTRY = ROOT / "app" / "rag" / "knowledge_registry.py"
IM_DISPATCHER = ROOT / "app" / "im" / "dispatcher.py"

P26_RUNTIME_CANDIDATE_FILES = (
    ROOT / "app" / "release" / "canary.py",
    ROOT / "app" / "release" / "shadow_replay.py",
    ROOT / "app" / "release" / "traffic_rollback.py",
    ROOT / "app" / "release" / "effect_recovery.py",
    ROOT / "app" / "persistence" / "effect_journal_repo.py",
    ROOT / "app" / "persistence" / "canary_repo.py",
    ROOT / "app" / "gateway" / "canary.py",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "views" / "project" / "release" / "RecoveryView.vue",
    ROOT / "scripts" / "p26_canary_simulator.py",
    ROOT / "scripts" / "p26_traffic_rollback.py",
    ROOT / "scripts" / "p26_compensation_worker.py",
)
P26_REQUIRED_PROOF_FILES = P26_RUNTIME_CANDIDATE_FILES

REQUIRED_APPROVAL_MARKERS = (
    (
        "P26_ENV_MEMORY_KNOWLEDGE_MIGRATION_APPROVED",
        "P26_ENV_MEMORY_KNOWLEDGE_MIGRATION",
        "Environment/Memory/Knowledge migration and sentinels are not approved",
    ),
    (
        "P26_P09_SIDE_EFFECT_ROLLBACK_DIRECTION_APPROVED",
        "P26_P09_SIDE_EFFECT_ROLLBACK_DIRECTION",
        "P09 side-effect/rollback direction is not approved",
    ),
    (
        "P26_B05_TRAFFIC_CANARY_EXECUTION_APPROVED",
        "P26_B05_TRAFFIC_CANARY_EXECUTION",
        "B-05 Traffic canary execution is not approved",
    ),
    (
        "P26_CANARY_SHADOW_ADR_APPROVED",
        "P26_CANARY_SHADOW_ADR",
        "Canary/Shadow ADR is not approved",
    ),
    (
        "P26_SIDE_EFFECT_INVENTORY_APPROVED",
        "P26_SIDE_EFFECT_INVENTORY",
        "side-effect inventory is not approved",
    ),
    (
        "P26_TRAFFIC_STOP_SESSION_POLICY_APPROVED",
        "P26_TRAFFIC_STOP_SESSION_POLICY",
        "traffic stop/session policy is not approved",
    ),
    (
        "P26_EFFECT_JOURNAL_COMPENSATION_POLICY_APPROVED",
        "P26_EFFECT_JOURNAL_COMPENSATION_POLICY",
        "Effect Journal compensation policy is not approved",
    ),
    (
        "P26_RECOVERY_VERIFICATION_RUNBOOK_APPROVED",
        "P26_RECOVERY_VERIFICATION_RUNBOOK",
        "recovery verification/runbook is not approved",
    ),
)

REQUIRED_STOP_LINES = (
    "Do not create or wire Canary/Shadow/Traffic rollback runtime while prerequisites are blocked.",
    "Do not start production canary, production shadow replay or production cohort.",
    "Do not allow IM/webhook/high-risk tool external send in shadow.",
    "Do not write prod Memory or prod Knowledge during shadow/canary.",
    "Do not switch in-flight Session Revision or Deployment mid-run.",
    "Do not execute compensation or manual action without Effect Journal owner/ticket/reversible_until/verification.",
    "Do not mark rollback green while outstanding compensation, manual action or irreversible effect remains.",
    "Do not claim traffic pointer rollback reverses external/data-plane effects.",
    "Do not close Incident or full promote without recovery verification=passed.",
    "Do not enable irreversible action without explicit business approval.",
)
REQUIRED_ADR_TERMS = (
    "shadow replay",
    "no external send",
    "IM",
    "webhook",
    "high-risk tool",
    "Knowledge uses immutable snapshot",
    "Memory writes go to ephemeral overlay",
    "automatic stop",
    "prod canary Session pins Revision and Deployment",
    "canary overlay",
    "prod registry/index is not changed",
    "Promote discards overlay by default",
    "independent approval",
    "conflict check",
    "PII check",
    "retention check",
    "audit",
    "Traffic Policy states",
    "canary",
    "observing",
    "promoted",
    "traffic_rolled_back",
    "operation",
    "fencing",
    "idempotency",
    "stops new traffic",
    "previous Deployment",
    "does not claim to undo external or data-plane effects",
    "in-flight Session",
    "drain",
    "old-version-complete",
    "audited terminate",
    "Effect Journal",
    "effect owner",
    "remote_effect_id",
    "side_effect_class",
    "reversible_until",
    "compensation handler",
    "manual runbook",
    "irreversible reason",
    "ticket",
    "verification state",
    "manual_action_required",
    "irreversible",
    "control_state_reverted",
    "outstanding_compensations",
    "irreversible_effects",
    "verification=passed",
    "alert",
    "trace",
    "eval",
    "release",
)
REQUIRED_SPRINT_TERMS = (
    "P26 preflight blocked",
    "P12 operation/effect",
    "P20 rollup/cost/retention",
    "P24 Evaluation",
    "P25 Release/Traffic",
    "Environment/Memory/Knowledge migration",
    "P09 side-effect/rollback direction",
    "B-05 Traffic canary execution",
    "side-effect inventory",
    "shadow external send=0",
    "Memory/Knowledge prod pollution=0",
    "traffic_rolled_back",
    "Effect Journal",
    "manual_action_required",
    "irreversible",
    "verification=passed",
    "not CPv2 Canary/Recovery authority",
)


@dataclass(frozen=True)
class P26Blocker:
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
    return [_rel(path) for path in P26_RUNTIME_CANDIDATE_FILES if path.exists()]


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
    return [_rel(path) for path in P26_REQUIRED_PROOF_FILES if path.exists()]


def audit_runtime_proof_files() -> dict[str, Any]:
    errors: list[str] = []
    missing_files = [_rel(path) for path in P26_REQUIRED_PROOF_FILES if not path.exists()]
    if missing_files:
        errors.append("P26 proof files missing: " + ", ".join(missing_files))

    checks: tuple[tuple[Path, tuple[str, ...]], ...] = (
        (
            ROOT / "app" / "release" / "canary.py",
            (
                "CanaryPlan",
                "TrafficPolicyState",
                "PRODUCTION_CANARY_ALLOWED = False",
                "EXTERNAL_SEND_IN_SHADOW_ALLOWED = False",
                "ROLLBACK_REVERSES_EFFECTS_CLAIM_ALLOWED = False",
                "INCIDENT_CLOSE_ALLOWED = False",
                "prod_registry_index_changed",
            ),
        ),
        (
            ROOT / "app" / "release" / "shadow_replay.py",
            (
                "ShadowReplayPlan",
                "shadow external send=0",
                "Memory/Knowledge prod pollution=0",
                "simulate_shadow_replay",
            ),
        ),
        (
            ROOT / "app" / "release" / "traffic_rollback.py",
            (
                "TrafficRollbackResult",
                "traffic_rolled_back",
                "control_state_reverted",
                "outstanding_compensations",
                "manual_actions",
                "irreversible_effects",
                "verification_state",
            ),
        ),
        (
            ROOT / "app" / "release" / "effect_recovery.py",
            (
                "EffectJournalEntry",
                "EffectDisposition",
                "manual_action_required",
                "irreversible",
                "RecoveryVerification",
                "verification=passed",
            ),
        ),
        (
            ROOT / "app" / "persistence" / "effect_journal_repo.py",
            ("InMemoryEffectJournalRepository", "EffectJournalEntry"),
        ),
        (
            ROOT / "app" / "persistence" / "canary_repo.py",
            ("InMemoryCanaryRepository", "assert_same_authority"),
        ),
        (
            ROOT / "app" / "gateway" / "canary.py",
            ("CanaryRecoveryProofService", "shadow_preview", "stop_traffic_preview", "recovery_preview"),
        ),
        (
            ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "views" / "project" / "release" / "RecoveryView.vue",
            (
                "verification=passed",
                "release.recovery.production_rollback",
                "release.recovery.incident_close",
                "release.recovery.compensation_worker",
            ),
        ),
        (
            ROOT / "scripts" / "p26_canary_simulator.py",
            ("build_canary_simulation", "production_canary_allowed", "external_send_in_shadow_allowed"),
        ),
        (
            ROOT / "scripts" / "p26_traffic_rollback.py",
            ("build_rollback_preview", "rollback_reverses_effects_claim_allowed", "traffic_rollback"),
        ),
        (
            ROOT / "scripts" / "p26_compensation_worker.py",
            ("build_compensation_preview", "worker_started", "manual_action_executed", "irreversible_action_general_approval"),
        ),
    )
    for path, terms in checks:
        text = _read_optional(path)
        missing = _missing_terms(text, terms)
        if missing:
            errors.append(f"P26 proof file {_rel(path)} missing terms: {', '.join(missing)}")

    errors.extend(p23.audit_r0_vue_proof_files(P26_REQUIRED_PROOF_FILES))
    proof_text = "\n".join(_read_optional(path) for path in P26_REQUIRED_PROOF_FILES)
    shared_gate_text = _read_optional(
        ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "components" / "R0ProofView.vue"
    )
    shared_gate_missing = _missing_terms(shared_gate_text, ("CapabilityGate", 'state="unsupported"'))
    if shared_gate_missing:
        errors.append("P26 shared R0 proof gate missing terms: " + ", ".join(shared_gate_missing))
    if ':closed-actions="closedActions"' not in proof_text:
        errors.append("P26 recovery view must bind closedActions into the shared fail-closed proof view")
    forbidden_terms = (
        "PRODUCTION_CANARY_ALLOWED = True",
        "EXTERNAL_SEND_IN_SHADOW_ALLOWED = True",
        "ROLLBACK_REVERSES_EFFECTS_CLAIM_ALLOWED = True",
        "INCIDENT_CLOSE_ALLOWED = True",
        "production_canary_allowed\": True",
        "external_send_in_shadow_allowed\": True",
        "rollback_reverses_effects_claim_allowed\": True",
        "worker_started\": True",
        "manual_action_executed\": True",
        "irreversible_action_general_approval\": True",
    )
    for term in forbidden_terms:
        if term in proof_text:
            errors.append(f"P26 proof contains forbidden enablement term: {term}")

    return {
        "errors": errors,
        "proof_files": _existing_required_proof_files(),
        "proof_file_count": len(_existing_required_proof_files()),
        "required_proof_file_count": len(P26_REQUIRED_PROOF_FILES),
    }


def audit_static_safety(
    p12_script_text: str,
    p25_sprint_text: str,
    p00_threat_text: str,
    knowledge_registry_text: str,
    im_dispatcher_text: str,
) -> dict[str, Any]:
    p12_effect_terms_present = "Effect Journal" in p12_script_text and "manual_action_required" in p12_script_text
    p25_blocks_p26_present = "P26 may consume this P25 document as a negative preflight input only" in p25_sprint_text
    threat_effect_journal_present = "effect journal" in p00_threat_text.lower()
    knowledge_static_present = "Knowledge" in knowledge_registry_text or "knowledge" in knowledge_registry_text.lower()
    im_dispatch_static_present = "dispatcher" in im_dispatcher_text.lower() or "dispatch" in im_dispatcher_text.lower()
    canary_runtime_wired = any(
        term in p25_sprint_text
        for term in (
            "control_v2_canary_enabled=true",
            "P26 runtime enabled",
            "production canary approved",
        )
    )
    return {
        "p12_effect_terms_present": p12_effect_terms_present,
        "p25_blocks_p26_present": p25_blocks_p26_present,
        "threat_effect_journal_present": threat_effect_journal_present,
        "knowledge_static_present": knowledge_static_present,
        "im_dispatch_static_present": im_dispatch_static_present,
        "canary_runtime_wired": canary_runtime_wired,
        "static_safe": p12_effect_terms_present and p25_blocks_p26_present and threat_effect_journal_present,
    }


def audit_preflight_texts(
    p26_sprint_text: str,
    p26_adr_text: str,
    dependency_reports: dict[str, dict[str, Any]],
    static_safety: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P26Blocker] = []
    combined_text = p26_sprint_text + "\n" + p26_adr_text

    dependency_blockers = (
        ("P12_OPERATION_EFFECT", "P12 operation/effect is not stable", "p12"),
        ("P20_ROLLUP_COST_RETENTION", "P20 rollup/cost/retention is not stable", "p20"),
        ("P24_EVALUATION", "P24 Evaluation is not stable", "p24"),
        ("P25_RELEASE_TRAFFIC", "P25 Release/Traffic is not stable", "p25"),
    )
    for blocker_id, reason, key in dependency_blockers:
        report = dependency_reports[key]
        if not _implementation_allowed(report):
            blockers.append(
                P26Blocker(
                    id=blocker_id,
                    status=str(_summary(report).get("preflight_status", "unknown")),
                    reason=reason,
                )
            )

    for marker, blocker_id, reason in REQUIRED_APPROVAL_MARKERS:
        if not _approval_confirmed(combined_text, marker):
            blockers.append(P26Blocker(id=blocker_id, status="missing_signed_marker", reason=reason))

    for invalid_marker, message in (
        ("P26_PRODUCTION_CANARY_ENABLE_APPROVED", "P26 must not approve production canary enablement"),
        ("P26_EXTERNAL_SEND_IN_SHADOW_APPROVED", "P26 must not approve external send in shadow"),
        ("P26_CLAIM_ROLLBACK_REVERSES_EFFECTS_APPROVED", "P26 must not claim rollback reverses effects"),
        ("P26_IRREVERSIBLE_ACTION_GENERAL_APPROVED", "P26 must not generally approve irreversible actions"),
    ):
        if _approval_confirmed(combined_text, invalid_marker):
            errors.append(message)

    if static_safety.get("canary_runtime_wired") and blockers:
        errors.append("P26 Canary/Recovery runtime appears wired while prerequisites are missing")
    if not static_safety.get("static_safe"):
        errors.append("P26 static safety failed: effect/P25/threat evidence is missing")

    if blockers:
        if "P26 preflight blocked" not in p26_sprint_text:
            errors.append("P26 sprint doc must explicitly record P26 preflight blocked while prerequisites are missing")
        for stop_line in REQUIRED_STOP_LINES:
            if stop_line not in p26_sprint_text:
                errors.append(f"P26 sprint doc missing stop-line constraint: {stop_line}")
        missing_adr = _missing_terms(p26_adr_text, REQUIRED_ADR_TERMS)
        if missing_adr:
            errors.append(f"P26 ADR missing terms: {', '.join(missing_adr)}")
        missing_sprint = _missing_terms(p26_sprint_text, REQUIRED_SPRINT_TERMS)
        if missing_sprint:
            errors.append(f"P26 sprint doc missing terms: {', '.join(missing_sprint)}")
    else:
        warnings.append("P26 dependencies appear ready; production canary and irreversible actions still require separate approvals")

    ready = not blockers and not errors
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": "ready_for_canary_effect_recovery_implementation" if ready else "blocked_preflight_only",
        "implementation_allowed": ready,
        "shadow_model_allowed": ready,
        "canary_model_allowed": ready,
        "traffic_stop_model_allowed": ready,
        "effect_journal_compensation_model_allowed": ready,
        "recovery_verification_model_allowed": ready,
        "production_canary_allowed": False,
        "external_send_in_shadow_allowed": False,
        "rollback_reverses_effects_claim_allowed": False,
        "incident_close_allowed": False,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p26_sprint_text = _read_required(P26_SPRINT, errors)
    p26_adr_text = _read_required(P26_ADR, errors)
    p12_script_text = _read_required(P12_SCRIPT, errors)
    p25_sprint_text = _read_required(P25_SPRINT, errors)
    p00_threat_text = _read_required(P00_THREAT, errors)
    knowledge_registry_text = _read_required(RAG_KNOWLEDGE_REGISTRY, errors)
    im_dispatcher_text = _read_required(IM_DISPATCHER, errors)
    dependency_reports = {
        "p12": p12.audit_repo(),
        "p20": p20.audit_repo(),
        "p24": p24.audit_repo(),
        "p25": p25.audit_repo(),
    }
    static_safety = audit_static_safety(
        p12_script_text,
        p25_sprint_text,
        p00_threat_text,
        knowledge_registry_text,
        im_dispatcher_text,
    )
    preflight = audit_preflight_texts(p26_sprint_text, p26_adr_text, dependency_reports, static_safety)
    runtime_proof = audit_runtime_proof_files()
    errors.extend(preflight["errors"])
    runtime_files = _existing_runtime_files()
    if preflight["preflight_status"] != "ready_for_canary_effect_recovery_implementation" and runtime_files:
        errors.append("P26 Canary/Recovery runtime files exist while prerequisites are missing: " + ", ".join(runtime_files))
    if preflight["preflight_status"] == "ready_for_canary_effect_recovery_implementation":
        errors.extend(runtime_proof["errors"])
    implementation_status = preflight["preflight_status"]
    if preflight["preflight_status"] == "ready_for_canary_effect_recovery_implementation" and not runtime_proof["errors"]:
        implementation_status = "core_modules_present"
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_status": implementation_status,
        "implementation_allowed": preflight["implementation_allowed"],
        "shadow_model_allowed": preflight["shadow_model_allowed"],
        "canary_model_allowed": preflight["canary_model_allowed"],
        "traffic_stop_model_allowed": preflight["traffic_stop_model_allowed"],
        "effect_journal_compensation_model_allowed": preflight["effect_journal_compensation_model_allowed"],
        "recovery_verification_model_allowed": preflight["recovery_verification_model_allowed"],
        "production_canary_allowed": preflight["production_canary_allowed"],
        "external_send_in_shadow_allowed": preflight["external_send_in_shadow_allowed"],
        "rollback_reverses_effects_claim_allowed": preflight["rollback_reverses_effects_claim_allowed"],
        "incident_close_allowed": preflight["incident_close_allowed"],
        "blocker_count": len(preflight["blockers"]),
        "runtime_file_count": len(runtime_files),
        "p12_preflight_status": _summary(dependency_reports["p12"]).get("preflight_status"),
        "p20_preflight_status": _summary(dependency_reports["p20"]).get("preflight_status"),
        "p24_preflight_status": _summary(dependency_reports["p24"]).get("preflight_status"),
        "p25_preflight_status": _summary(dependency_reports["p25"]).get("preflight_status"),
        "p12_effect_terms_present": static_safety.get("p12_effect_terms_present"),
        "p25_blocks_p26_present": static_safety.get("p25_blocks_p26_present"),
        "threat_effect_journal_present": static_safety.get("threat_effect_journal_present"),
        "knowledge_static_present": static_safety.get("knowledge_static_present"),
        "im_dispatch_static_present": static_safety.get("im_dispatch_static_present"),
        "canary_runtime_wired": static_safety.get("canary_runtime_wired"),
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
    parser = argparse.ArgumentParser(description="Validate P26 Canary/Effect/Recovery preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P12/P20/P24/P25 and P26 approvals allow implementation",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P26 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P26 Canary/Effect/Recovery implementation is not approved because prerequisites are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
