"""P12 operation/outbox/audit/effect preflight gate.

This script is read-only. It prevents P12 command infrastructure from starting
before P10 scope/action registry and P09 B-06 KMS/WORM decisions are signed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import scripts.audit_p10_identity_scope_authz as p10
import scripts.audit_p11_cursor_repository as p11


ROOT = Path(__file__).resolve().parents[1]
P09_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p09-stage1a-adr-decision-log-2026-07-12.md"
P12_SPRINT = ROOT / "docs" / "sprints" / "sprint-47-cpv2-p12-operation-outbox-audit-effect.md"

APPROVED_STATUS = "approved_for_implementation"
P12_CANDIDATE_RUNTIME_MODULES = (
    ROOT / "app" / "persistence" / "operation_state.py",
    ROOT / "app" / "persistence" / "operation_repo.py",
    ROOT / "app" / "persistence" / "outbox.py",
    ROOT / "app" / "persistence" / "effect_journal.py",
    ROOT / "app" / "persistence" / "audit_intent.py",
    ROOT / "app" / "workers" / "operation_dispatcher.py",
)
REQUIRED_IMPLEMENTATION_SYMBOLS = {
    ROOT / "app" / "persistence" / "operation_state.py": (
        "OperationState",
        "OperationRecord",
        "transition_operation",
        "fencing_token",
    ),
    ROOT / "app" / "persistence" / "operation_repo.py": (
        "OperationRequest",
        "canonical_request_hash",
        "InMemoryOperationRepository",
        "IdempotencyConflict",
    ),
    ROOT / "app" / "persistence" / "outbox.py": (
        "OutboxMessage",
        "InMemoryOutbox",
        "lease",
        "fencing_token",
    ),
    ROOT / "app" / "persistence" / "effect_journal.py": (
        "EffectRecord",
        "InMemoryEffectJournal",
        "side_effect_class",
        "reversible_until",
    ),
    ROOT / "app" / "persistence" / "audit_intent.py": (
        "AuditIntent",
        "AuditReceipt",
        "LocalTestAuditSigner",
        "assert_production_kms_worm_ready",
    ),
    ROOT / "app" / "workers" / "operation_dispatcher.py": (
        "OperationDispatcher",
        "dispatch_once",
        "lease",
        "effect_journal",
    ),
}
REQUIRED_STOP_LINES = (
    "Do not implement production Command/Operation runtime before P10 scope/action registry is stable.",
    "Do not claim production audit hardening without signed B-06 KMS/WORM decision.",
    "Do not enable `control_v2_commands`.",
    "Do not dispatch real external side effects.",
    "Do not retry unknown outcome automatically.",
    "Do not conflate control-plane rollback with external/data-plane effect reversal.",
)
REQUIRED_STATE_TERMS = (
    "requested",
    "pending_approval",
    "approved",
    "queued",
    "running",
    "succeeded",
    "failed",
    "control_rolled_back",
    "compensation_pending",
    "compensated",
    "manual_action_required",
    "expired",
    "fencing token",
)
REQUIRED_IDEMPOTENCY_TERMS = (
    "Canonical request hash",
    "Idempotency-Key",
    "same key + different hash",
    "same key + in-flight",
    "same key + pending",
    "same key + terminal",
    "unknown outcome",
    "503 reconciliation required",
)
REQUIRED_CONTRACT_TERMS = (
    "Operation row",
    "Audit intent",
    "Local state change",
    "Outbox message",
    "External calls occur only after intent/outbox commit",
    "audit receipt",
    "Effect Journal",
    "side_effect_class",
    "remote_effect_id",
    "reversible_until",
    "irreversible reason",
    "KMS/WORM",
    "online incremental verify",
    "offline full verify",
)


@dataclass(frozen=True)
class P12Blocker:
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


def _decision_row(text: str, decision_id: str) -> str:
    pattern = re.compile(rf"^\|\s*{re.escape(decision_id)}(?:\s|\|).*", re.MULTILINE)
    match = pattern.search(text)
    return match.group(0) if match else ""


def _b06_status(p09_adr_text: str) -> str:
    row = _decision_row(p09_adr_text, "B-06")
    if not row:
        return "missing"
    if APPROVED_STATUS in row and "blocked_pending" not in row:
        return APPROVED_STATUS
    if "blocked_pending_security_sre_compliance_adr" in row:
        return "blocked_pending_security_sre_compliance_adr"
    if "blocked_pending" in row:
        return "blocked_pending"
    return "not_approved_for_implementation"


def _existing_runtime_modules() -> list[str]:
    return [_rel(path) for path in P12_CANDIDATE_RUNTIME_MODULES if path.exists()]


def _audit_runtime_modules() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    modules: list[str] = []
    for path, symbols in REQUIRED_IMPLEMENTATION_SYMBOLS.items():
        if not path.exists():
            errors.append(f"P12 missing runtime module: {_rel(path)}")
            continue
        text = path.read_text(encoding="utf-8")
        modules.append(_rel(path))
        if "import app.gateway.main" in text or "from app.gateway import main" in text or "from app.gateway.main import" in text:
            errors.append(f"P12 runtime module must not import gateway main: {_rel(path)}")
        for symbol in symbols:
            if symbol not in text:
                errors.append(f"P12 runtime module {_rel(path)} missing symbol/term: {symbol}")
    return errors, modules


def audit_preflight_texts(
    p12_sprint_text: str,
    p09_adr_text: str,
    p10_report: dict[str, Any],
    p11_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P12Blocker] = []
    p10_summary = p10_report.get("summary", {})
    if not p10_summary.get("implementation_allowed"):
        blockers.append(
            P12Blocker(
                id="P10_SCOPE_ACTION_REGISTRY",
                status=str(p10_summary.get("preflight_status", "unknown")),
                reason="P10 scope/action registry and authorization contract are not implementation-ready",
            )
        )
    p11_summary = (p11_report or {"summary": {"implementation_allowed": True}}).get("summary", {})
    if not p11_summary.get("implementation_allowed"):
        blockers.append(
            P12Blocker(
                id="P11_CURSOR_REPOSITORY",
                status=str(p11_summary.get("preflight_status", "unknown")),
                reason="P11 cursor/repository contract is not implementation-ready",
            )
        )
    b06_status = _b06_status(p09_adr_text)
    if b06_status != APPROVED_STATUS:
        blockers.append(
            P12Blocker(
                id="B-06_KMS_WORM",
                status=b06_status,
                reason="B-06 KMS/WORM implementation decision is not signed",
            )
        )
    if blockers:
        if "preflight blocked" not in p12_sprint_text:
            errors.append("P12 sprint doc must explicitly record preflight blocked while approvals are missing")
        for term in REQUIRED_STOP_LINES:
            if term not in p12_sprint_text:
                errors.append(f"P12 sprint doc missing stop-line constraint: {term}")
        for term in REQUIRED_STATE_TERMS:
            if term not in p12_sprint_text:
                errors.append(f"P12 sprint doc missing operation state term: {term}")
        for term in REQUIRED_IDEMPOTENCY_TERMS:
            if term not in p12_sprint_text:
                errors.append(f"P12 sprint doc missing idempotency term: {term}")
        for term in REQUIRED_CONTRACT_TERMS:
            if term not in p12_sprint_text:
                errors.append(f"P12 sprint doc missing contract term: {term}")
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "b06_status": b06_status,
        "preflight_status": "ready_for_implementation" if not blockers else "blocked_missing_p10_or_b06",
        "implementation_allowed": not blockers,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p12_sprint_text = _read_required(P12_SPRINT, errors)
    p09_adr_text = _read_required(P09_ADR, errors)
    p10_report = p10.audit_repo()
    p11_report = p11.audit_repo()
    preflight = audit_preflight_texts(p12_sprint_text, p09_adr_text, p10_report, p11_report)
    errors.extend(preflight["errors"])
    runtime_modules = _existing_runtime_modules()
    if preflight["preflight_status"] != "ready_for_implementation" and runtime_modules:
        errors.append("P12 runtime modules exist while approvals are missing: " + ", ".join(runtime_modules))
    implementation_status = "not_started"
    if preflight["preflight_status"] == "ready_for_implementation":
        runtime_errors, runtime_modules = _audit_runtime_modules()
        errors.extend(runtime_errors)
        implementation_status = "core_modules_present" if not runtime_errors else "core_modules_incomplete"
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_allowed": preflight["implementation_allowed"],
        "implementation_status": implementation_status,
        "blocker_count": len(preflight["blockers"]),
        "runtime_module_count": len(runtime_modules),
        "required_runtime_module_count": len(P12_CANDIDATE_RUNTIME_MODULES),
        "p10_preflight_status": p10_report.get("summary", {}).get("preflight_status"),
        "p11_preflight_status": p11_report.get("summary", {}).get("preflight_status"),
        "b06_status": preflight["b06_status"],
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": preflight["warnings"],
        "blockers": preflight["blockers"],
        "p10_summary": p10_report.get("summary", {}),
        "p11_summary": p11_report.get("summary", {}),
        "runtime_modules": runtime_modules,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P12 operation/outbox/audit/effect preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P10 and B-06 allow P12 implementation to start",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P12 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P12 implementation is not approved because P10 or B-06 is not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
