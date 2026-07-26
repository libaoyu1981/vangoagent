"""P14 control-object migration/cutover preflight gate.

This script is read-only. It prevents P14 backfill, dual-write and cutover work
from starting before P11/P12/P13 contracts, B-07 retention policy and migration
ADR approvals are available.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import scripts.audit_p11_cursor_repository as p11
import scripts.audit_p12_operation_outbox as p12
import scripts.audit_p13_registry_identity as p13


ROOT = Path(__file__).resolve().parents[1]
P09_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p09-stage1a-adr-decision-log-2026-07-12.md"
P14_SPRINT = ROOT / "docs" / "sprints" / "sprint-49-cpv2-p14-control-object-migration-dualreadwrite.md"

APPROVED_STATUS = "approved_for_implementation"
P14_CANDIDATE_RUNTIME_MODULES = (
    ROOT / "scripts" / "migrate_p14_control_objects.py",
    ROOT / "app" / "persistence" / "control_object_migration.py",
    ROOT / "app" / "persistence" / "approval_dual_write.py",
    ROOT / "app" / "persistence" / "profile_config_migration.py",
    ROOT / "app" / "persistence" / "memory_knowledge_migration.py",
    ROOT / "app" / "persistence" / "skill_mcp_automation_im_migration.py",
)
REQUIRED_IMPLEMENTATION_SYMBOLS = {
    ROOT / "scripts" / "migrate_p14_control_objects.py": (
        "dry-run by default",
        "--dry-run",
        "--apply",
        "production --apply",
        "MigrationTool",
    ),
    ROOT / "app" / "persistence" / "control_object_migration.py": (
        "MigrationReport",
        "MigrationCheckpoint",
        "dry_run",
        "reentrant",
        "checkpointed",
        "pausable/resumable",
        "tenant/project/resource/version/status/digest",
        "metadata-only",
    ),
    ROOT / "app" / "persistence" / "approval_dual_write.py": (
        "ApprovalDualWriteContract",
        "pending set",
        "content_ref",
        "do_not_replay_executed_approval",
    ),
    ROOT / "app" / "persistence" / "profile_config_migration.py": (
        "ProfileConfigMigrationRecord",
        "profile_key",
        "bootstrap revision",
        "fail-close",
    ),
    ROOT / "app" / "persistence" / "memory_knowledge_migration.py": (
        "MemoryKnowledgeMigrationRecord",
        "tenant/project/environment/agent namespace",
        "immutable knowledge snapshot/index binding",
        "quarantine",
    ),
    ROOT / "app" / "persistence" / "skill_mcp_automation_im_migration.py": (
        "ResourceAliasMigrationRecord",
        "external old ID as alias",
        "SecretRef",
        "write_amplification",
    ),
}
REQUIRED_STOP_LINES = (
    "Do not run production `--apply`, cutover, primary switch or dual-write.",
    "Do not copy body/content/ref payloads before B-07 retention/data residency/legal hold/delete SLA is signed.",
    "Do not cross data residency boundary in backfill.",
    "Do not generate canonical IDs before P13 registry/ID map baseline is ready.",
    "Do not write migrated state without P12 operation/audit.",
    "Do not cut primary when any tenant/project/resource diff is non-zero.",
    "Do not replay approvals or external effects during rollback.",
    "Do not migrate UsageFact authority in P14; Usage remains P19/P20.",
)
REQUIRED_FAMILY_TERMS = (
    "Approval",
    "Profile / Config",
    "Memory / Knowledge",
    "Skill / MCP / Automation / IM",
    "Usage",
    "pending set",
    "content_ref",
    "profile_key → agent_id",
    "tenant/project/environment/agent namespace",
    "immutable knowledge snapshot/index binding",
    "external old ID as alias",
)
REQUIRED_MIGRATION_TERMS = (
    "dry-run by default",
    "reentrant",
    "checkpointed",
    "pausable/resumable",
    "tenant/project/resource/version/status/digest",
    "mappable",
    "diff",
    "conflict",
    "quarantine",
    "blocked",
    "lag",
    "max dual-write window",
    "auto-stop threshold",
)


@dataclass(frozen=True)
class P14Blocker:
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


def _b07_status(p09_adr_text: str) -> str:
    row = _decision_row(p09_adr_text, "B-07")
    if not row:
        return "missing"
    if APPROVED_STATUS in row and "blocked_pending" not in row:
        return APPROVED_STATUS
    if "blocked_pending_compliance_data_policy" in row:
        return "blocked_pending_compliance_data_policy"
    if "blocked_pending" in row:
        return "blocked_pending"
    return "not_approved_for_implementation"


def _existing_runtime_modules() -> list[str]:
    return [_rel(path) for path in P14_CANDIDATE_RUNTIME_MODULES if path.exists()]


def _audit_runtime_modules() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    modules: list[str] = []
    for path, symbols in REQUIRED_IMPLEMENTATION_SYMBOLS.items():
        if not path.exists():
            errors.append(f"P14 missing runtime module: {_rel(path)}")
            continue
        text = path.read_text(encoding="utf-8")
        modules.append(_rel(path))
        if "import app.gateway.main" in text or "from app.gateway import main" in text or "from app.gateway.main import" in text:
            errors.append(f"P14 runtime module must not import gateway main: {_rel(path)}")
        for symbol in symbols:
            if symbol not in text:
                errors.append(f"P14 runtime module {_rel(path)} missing symbol/term: {symbol}")
    return errors, modules


def audit_preflight_texts(
    p14_sprint_text: str,
    p09_adr_text: str,
    p11_report: dict[str, Any],
    p12_report: dict[str, Any],
    p13_report: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P14Blocker] = []
    if not p11_report.get("summary", {}).get("implementation_allowed"):
        blockers.append(
            P14Blocker(
                id="P11_CONTRACT",
                status=str(p11_report.get("summary", {}).get("preflight_status", "unknown")),
                reason="P11 repository/list contract is not implementation-ready",
            )
        )
    if not p12_report.get("summary", {}).get("implementation_allowed"):
        blockers.append(
            P14Blocker(
                id="P12_OPERATION",
                status=str(p12_report.get("summary", {}).get("preflight_status", "unknown")),
                reason="P12 operation/write contract is not implementation-ready",
            )
        )
    if not p13_report.get("summary", {}).get("implementation_allowed"):
        blockers.append(
            P14Blocker(
                id="P13_REGISTRY",
                status=str(p13_report.get("summary", {}).get("preflight_status", "unknown")),
                reason="P13 registry/ID map baseline is not implementation-ready",
            )
        )
    b07_status = _b07_status(p09_adr_text)
    if b07_status != APPROVED_STATUS:
        blockers.append(
            P14Blocker(
                id="B-07_RETENTION",
                status=b07_status,
                reason="B-07 retention/data residency/legal hold/delete SLA is not signed",
            )
        )
    if "MIGRATION_ADR_APPROVED_FOR_IMPLEMENTATION" not in p14_sprint_text:
        blockers.append(
            P14Blocker(
                id="MIGRATION_ADR",
                status="missing_signed_migration_adr",
                reason="Migration ADR with source of truth, owner, dual-write window, checkpoint, cutover and rollback is not signed",
            )
        )
    if blockers:
        if "preflight blocked" not in p14_sprint_text:
            errors.append("P14 sprint doc must explicitly record preflight blocked while dependencies are missing")
        for term in REQUIRED_STOP_LINES:
            if term not in p14_sprint_text:
                errors.append(f"P14 sprint doc missing stop-line constraint: {term}")
        for term in REQUIRED_FAMILY_TERMS:
            if term not in p14_sprint_text:
                errors.append(f"P14 sprint doc missing object-family term: {term}")
        for term in REQUIRED_MIGRATION_TERMS:
            if term not in p14_sprint_text:
                errors.append(f"P14 sprint doc missing migration/reconciliation term: {term}")
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "b07_status": b07_status,
        "preflight_status": "ready_for_implementation" if not blockers else "blocked_missing_dependencies",
        "implementation_allowed": not blockers,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p14_sprint_text = _read_required(P14_SPRINT, errors)
    p09_adr_text = _read_required(P09_ADR, errors)
    p11_report = p11.audit_repo()
    p12_report = p12.audit_repo()
    p13_report = p13.audit_repo()
    preflight = audit_preflight_texts(p14_sprint_text, p09_adr_text, p11_report, p12_report, p13_report)
    errors.extend(preflight["errors"])
    runtime_modules = _existing_runtime_modules()
    if preflight["preflight_status"] != "ready_for_implementation" and runtime_modules:
        errors.append("P14 migration/runtime modules exist while dependencies are missing: " + ", ".join(runtime_modules))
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
        "required_runtime_module_count": len(P14_CANDIDATE_RUNTIME_MODULES),
        "p11_preflight_status": p11_report.get("summary", {}).get("preflight_status"),
        "p12_preflight_status": p12_report.get("summary", {}).get("preflight_status"),
        "p13_preflight_status": p13_report.get("summary", {}).get("preflight_status"),
        "b07_status": preflight["b07_status"],
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": preflight["warnings"],
        "blockers": preflight["blockers"],
        "runtime_modules": runtime_modules,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P14 migration/cutover preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P11/P12/P13/B-07/migration ADR allow P14 implementation to start",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P14 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P14 implementation is not approved because dependencies or migration ADR are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
