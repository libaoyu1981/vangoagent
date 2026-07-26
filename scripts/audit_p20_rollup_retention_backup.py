"""P20 rollup / retention / backup / Usage authority preparation preflight gate.

This script is read-only. It prevents rollup runtime, production restore,
benchmark claims and Usage authority switch before P19, B-03, B-07, B-08 and
P20 owner approvals are ready.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import scripts.audit_p19_telemetry_consumer as p19


ROOT = Path(__file__).resolve().parents[1]
P09_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p09-stage1a-adr-decision-log-2026-07-12.md"
P20_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p20-rollup-retention-backup-cutover-adr-2026-07-12.md"
P20_SPRINT = ROOT / "docs" / "sprints" / "sprint-55-cpv2-p20-rollup-retention-backup-usage-authority-prep.md"
GATEWAY_MAIN = ROOT / "app" / "gateway" / "main.py"
BACKUP_HELPER = ROOT / "app" / "ops" / "backup.py"
USAGE_LEDGER = ROOT / "app" / "observability" / "usage_ledger.py"

APPROVED_STATUS = "approved_for_implementation"
BLOCKING_STATUS_MARKERS = (
    "candidate_not_approved_for_implementation",
    "blocked_pending",
    "reserved_for_",
    "not_approved_for_implementation",
)
REQUIRED_DECISIONS = ("B-03", "B-07", "B-08")

P20_RUNTIME_CANDIDATE_FILES = (
    ROOT / "app" / "observability" / "usage_rollup.py",
    ROOT / "app" / "observability" / "usage_authority.py",
    ROOT / "app" / "observability" / "usage_retention.py",
    ROOT / "app" / "persistence" / "usage_rollup_repo.py",
    ROOT / "app" / "persistence" / "usage_backup_repo.py",
    ROOT / "scripts" / "p20_usage_rollup.py",
    ROOT / "scripts" / "p20_usage_recompute.py",
    ROOT / "scripts" / "p20_usage_restore_drill.py",
    ROOT / "scripts" / "p20_usage_benchmark.py",
    ROOT / "scripts" / "p20_usage_cutover.py",
)
P20_REQUIRED_PROOF_FILES = (
    ROOT / "app" / "observability" / "usage_rollup.py",
    ROOT / "app" / "observability" / "usage_authority.py",
    ROOT / "app" / "observability" / "usage_retention.py",
    ROOT / "app" / "persistence" / "usage_rollup_repo.py",
    ROOT / "app" / "persistence" / "usage_backup_repo.py",
)

REQUIRED_APPROVAL_MARKERS = (
    (
        "P20_STORAGE_ROLLUP_RETENTION_BACKUP_ADR_APPROVED",
        "P20_STORAGE_ROLLUP_RETENTION_BACKUP_ADR",
        "storage/rollup/retention/backup ADR is not approved",
    ),
    (
        "P20_RESTORE_DRILL_RPO_RTO_APPROVED",
        "P20_RESTORE_DRILL_RPO_RTO",
        "restore drill and RPO/RTO are not approved",
    ),
    (
        "P20_FINANCE_PRECISION_PRICE_CATALOG_APPROVED",
        "P20_FINANCE_PRECISION_PRICE_CATALOG",
        "finance precision and price catalog owner are not approved",
    ),
    (
        "P20_HEADROOM_BENCHMARK_APPROVED",
        "P20_HEADROOM_BENCHMARK",
        "2x headroom benchmark plan is not approved",
    ),
    (
        "P20_CUTOVER_PREPARATION_PLAN_APPROVED",
        "P20_CUTOVER_PREPARATION_PLAN",
        "cutover preparation plan is not approved",
    ),
)

REQUIRED_STOP_LINES = (
    "Do not create or wire minute/hour rollup runtime.",
    "Do not execute production restore, restore drill against production, cutover or authority switch.",
    "Do not make new Usage billing, quota or cost authority.",
    "Do not fill missing/late source data with zero.",
    "Do not run unbounded recompute, replay, benchmark or backfill.",
    "Do not shorten retention or bypass legal hold by rollback.",
    "Do not include server absolute paths, secrets, prompt/response/tool args/RAG chunk/IM message/PII in backup DTO, metrics or rollup facts.",
    "Do not rewrite Audit hash chain due to Usage/Telemetry retention.",
    "Do not treat benchmark test points as approved capacity targets.",
    "Do not run Backup/Restore R4 without platform role, step-up/quorum/break-glass and change approval.",
)
REQUIRED_ADR_TERMS = (
    "raw→minute→hour→cold",
    "source of truth",
    "watermark",
    "as_of",
    "coverage",
    "lag",
    "partial/stale",
    "late/out-of-order/replay",
    "idempotent update",
    "recompute window",
    "sealed bucket",
    "reconciliation",
    "tolerance owner",
    "partition/index/compression/replication",
    "hot/warm/cold retention",
    "legal hold",
    "delete SLA",
    "data residency",
    "Audit hash chain",
    "versioned price catalog",
    "currency",
    "exchange-rate date",
    "allocation tags",
    "scope/day/model/price version",
    "backup/restore RPO/RTO",
    "restore verification",
    "restore to new target",
    "2× headroom",
    "dual-read compare",
    "source_event 防重",
)
REQUIRED_SPRINT_TERMS = (
    "P20 preflight blocked",
    "old UsageLedger remains authority",
    "partial/stale",
    "not 0",
    "scope/day/model/price version",
    "restore defaults to new target",
    "2× headroom",
    "stop settlement",
    "P21/P26/P27/P28 admission",
)


@dataclass(frozen=True)
class DecisionState:
    decision_id: str
    status: str
    row: str


@dataclass(frozen=True)
class P20Blocker:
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


def _decision_row(text: str, decision_id: str) -> str:
    pattern = re.compile(rf"^\|\s*{re.escape(decision_id)}(?:\s|\|).*", re.MULTILINE)
    match = pattern.search(text)
    return match.group(0) if match else ""


def _decision_state(text: str, decision_id: str) -> DecisionState:
    row = _decision_row(text, decision_id)
    if not row:
        return DecisionState(decision_id, "missing", "")
    if APPROVED_STATUS in row and not any(marker in row for marker in BLOCKING_STATUS_MARKERS):
        return DecisionState(decision_id, APPROVED_STATUS, row)
    for marker in BLOCKING_STATUS_MARKERS:
        if marker in row:
            if marker == "reserved_for_":
                reserved = re.search(r"reserved_for_[A-Za-z0-9_]+", row)
                return DecisionState(decision_id, reserved.group(0) if reserved else "reserved_for_later_gate", row)
            if marker == "blocked_pending":
                blocked = re.search(r"blocked_pending_[A-Za-z0-9_]+", row)
                return DecisionState(decision_id, blocked.group(0) if blocked else marker, row)
            return DecisionState(decision_id, marker, row)
    return DecisionState(decision_id, "not_approved_for_implementation", row)


def _approval_confirmed(text: str, marker: str) -> bool:
    return re.search(rf"(?m)^APPROVAL_CONFIRMED::{re.escape(marker)}\s+owner=", text) is not None


def _missing_terms(text: str, terms: tuple[str, ...]) -> list[str]:
    return [term for term in terms if term not in text]


def _existing_runtime_files() -> list[str]:
    return [_rel(path) for path in P20_RUNTIME_CANDIDATE_FILES if path.exists()]


def _existing_required_proof_files() -> list[str]:
    return [_rel(path) for path in P20_REQUIRED_PROOF_FILES if path.exists()]


def audit_static_safety(gateway_text: str, backup_text: str, usage_ledger_text: str) -> dict[str, Any]:
    usage_static = p19.audit_usage_static(gateway_text, usage_ledger_text)
    restore_default_dry_run = "dry_run: bool = True" in backup_text and "if dry_run:" in backup_text
    backup_secret_redacted = '"secret_included": False' in backup_text
    gateway_restore_closed = 'public["restore_supported"] = False' in gateway_text
    gateway_path_redaction = "_p08_redact_physical_paths" in gateway_text
    legacy_price_catalog_debt = "model_prices" in usage_ledger_text and "price_catalog_ref" not in usage_ledger_text
    return {
        **usage_static,
        "restore_default_dry_run": restore_default_dry_run,
        "backup_secret_redacted": backup_secret_redacted,
        "gateway_restore_closed": gateway_restore_closed,
        "gateway_path_redaction": gateway_path_redaction,
        "backup_static_safe": all(
            [
                restore_default_dry_run,
                backup_secret_redacted,
                gateway_restore_closed,
                gateway_path_redaction,
                usage_static.get("usage_get_readonly"),
            ]
        ),
        "legacy_price_catalog_debt": legacy_price_catalog_debt,
    }


def audit_preflight_texts(
    p20_sprint_text: str,
    p20_adr_text: str,
    p09_adr_text: str,
    p19_report: dict[str, Any],
    static_safety: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P20Blocker] = []
    combined_text = p20_sprint_text + "\n" + p20_adr_text

    if not _implementation_allowed(p19_report):
        blockers.append(
            P20Blocker(
                id="P19_CONSUMER_RECONCILIATION",
                status=str(_summary(p19_report).get("preflight_status", "unknown")),
                reason="P19 idempotent consumer and scoped reconciliation are not stable",
            )
        )

    decision_states = {decision_id: _decision_state(p09_adr_text, decision_id) for decision_id in REQUIRED_DECISIONS}
    for decision_id, state in decision_states.items():
        if state.status != APPROVED_STATUS:
            blockers.append(
                P20Blocker(
                    id=f"{decision_id}_NOT_APPROVED",
                    status=state.status,
                    reason=f"{decision_id} is not approved for P20 implementation",
                )
            )

    for marker, blocker_id, reason in REQUIRED_APPROVAL_MARKERS:
        if not _approval_confirmed(combined_text, marker):
            blockers.append(P20Blocker(id=blocker_id, status="missing_signed_marker", reason=reason))

    if _approval_confirmed(combined_text, "P20_USAGE_AUTHORITY_SWITCH_APPROVED"):
        errors.append("P20 must not approve Usage authority switch; switch requires a separate production change")
    if _approval_confirmed(combined_text, "P20_PRODUCTION_RESTORE_APPROVED"):
        errors.append("P20 must not approve production restore; production restore requires a separate R4 change")

    if not static_safety.get("backup_static_safe"):
        errors.append("P20 static safety failed: usage GET, backup redaction or restore default-closed evidence is missing")

    if blockers:
        if "P20 preflight blocked" not in p20_sprint_text:
            errors.append("P20 sprint doc must explicitly record P20 preflight blocked while prerequisites are missing")
        for stop_line in REQUIRED_STOP_LINES:
            if stop_line not in p20_sprint_text:
                errors.append(f"P20 sprint doc missing stop-line constraint: {stop_line}")
        missing_adr = _missing_terms(p20_adr_text, REQUIRED_ADR_TERMS)
        if missing_adr:
            errors.append(f"P20 ADR missing terms: {', '.join(missing_adr)}")
        missing_sprint = _missing_terms(p20_sprint_text, REQUIRED_SPRINT_TERMS)
        if missing_sprint:
            errors.append(f"P20 sprint doc missing terms: {', '.join(missing_sprint)}")
    else:
        warnings.append("P20 dependencies appear ready; production restore and authority switch still require separate changes")

    ready = not blockers and not errors
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "decision_states": {key: asdict(value) for key, value in decision_states.items()},
        "preflight_status": "ready_for_rollup_backup_preparation" if ready else "blocked_preflight_only",
        "implementation_allowed": ready,
        "rollup_runtime_allowed": ready,
        "production_restore_allowed": False,
        "usage_authority_switch_allowed": False,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p20_sprint_text = _read_required(P20_SPRINT, errors)
    p20_adr_text = _read_required(P20_ADR, errors)
    p09_adr_text = _read_required(P09_ADR, errors)
    gateway_text = _read_required(GATEWAY_MAIN, errors)
    backup_text = _read_required(BACKUP_HELPER, errors)
    usage_ledger_text = _read_required(USAGE_LEDGER, errors)
    p19_report = p19.audit_repo()
    static_safety = audit_static_safety(gateway_text, backup_text, usage_ledger_text)
    preflight = audit_preflight_texts(
        p20_sprint_text,
        p20_adr_text,
        p09_adr_text,
        p19_report,
        static_safety,
    )
    errors.extend(preflight["errors"])
    runtime_files = _existing_runtime_files()
    proof_files = _existing_required_proof_files()
    if preflight["preflight_status"] != "ready_for_rollup_backup_preparation" and runtime_files:
        errors.append("P20 rollup/backup/cutover runtime files exist while prerequisites are missing: " + ", ".join(runtime_files))
    implementation_status = (
        "core_modules_present"
        if len(proof_files) == len(P20_REQUIRED_PROOF_FILES)
        else "ready_missing_core_modules"
    )
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_allowed": preflight["implementation_allowed"],
        "implementation_status": implementation_status if preflight["implementation_allowed"] else "blocked",
        "rollup_runtime_allowed": preflight["rollup_runtime_allowed"],
        "production_restore_allowed": preflight["production_restore_allowed"],
        "usage_authority_switch_allowed": preflight["usage_authority_switch_allowed"],
        "blocker_count": len(preflight["blockers"]),
        "runtime_file_count": len(runtime_files),
        "proof_file_count": len(proof_files),
        "required_proof_file_count": len(P20_REQUIRED_PROOF_FILES),
        "p19_preflight_status": _summary(p19_report).get("preflight_status"),
        "b03_status": preflight["decision_states"].get("B-03", {}).get("status"),
        "b07_status": preflight["decision_states"].get("B-07", {}).get("status"),
        "b08_status": preflight["decision_states"].get("B-08", {}).get("status"),
        "usage_get_readonly": static_safety.get("usage_get_readonly"),
        "backup_static_safe": static_safety.get("backup_static_safe"),
        "legacy_price_catalog_debt": static_safety.get("legacy_price_catalog_debt"),
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": preflight["warnings"],
        "blockers": preflight["blockers"],
        "decision_states": preflight["decision_states"],
        "static_safety": static_safety,
        "runtime_files": runtime_files,
        "proof_files": proof_files,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P20 rollup/retention/backup preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P19/B-03/B-07/B-08 and P20 approvals allow implementation preparation",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P20 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P20 rollup/backup/authority preparation is not approved because prerequisites are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
