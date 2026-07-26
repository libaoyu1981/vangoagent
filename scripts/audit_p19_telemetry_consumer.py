"""P19 scoped telemetry consumer / UsageFact preflight gate.

This script is read-only. It prevents consumer runtime, production backfill,
replay, dual-read wiring and UsageFact authority switch before P18/P11/P14 and
P19 Data/SRE/Security approvals are ready.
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
import scripts.audit_p14_migration_cutover as p14
import scripts.audit_p18_telemetry as p18


ROOT = Path(__file__).resolve().parents[1]
P19_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p19-usagefact-consumer-adr-2026-07-12.md"
P19_SPRINT = ROOT / "docs" / "sprints" / "sprint-54-cpv2-p19-scoped-telemetry-consumer-usagefact.md"
GATEWAY_MAIN = ROOT / "app" / "gateway" / "main.py"
USAGE_LEDGER = ROOT / "app" / "observability" / "usage_ledger.py"

P19_RUNTIME_CANDIDATE_FILES = (
    ROOT / "app" / "observability" / "telemetry_consumer.py",
    ROOT / "app" / "observability" / "usage_consumer.py",
    ROOT / "app" / "observability" / "usage_fact.py",
    ROOT / "app" / "observability" / "usage_fact_repo.py",
    ROOT / "app" / "observability" / "usage_reconciliation.py",
    ROOT / "app" / "persistence" / "usage_fact_repo.py",
    ROOT / "app" / "persistence" / "usage_fact_repository.py",
    ROOT / "scripts" / "p19_usage_backfill.py",
    ROOT / "scripts" / "p19_usage_replay.py",
)
P19_REQUIRED_PROOF_FILES = (
    ROOT / "app" / "observability" / "telemetry_consumer.py",
    ROOT / "app" / "observability" / "usage_fact.py",
    ROOT / "app" / "observability" / "usage_fact_repo.py",
    ROOT / "app" / "observability" / "usage_reconciliation.py",
)

REQUIRED_APPROVAL_MARKERS = (
    (
        "P19_CONSUMER_USAGEFACT_ADR_APPROVED",
        "P19_CONSUMER_USAGEFACT_ADR",
        "Consumer/UsageFact ADR is not approved by Data/SRE/Security",
    ),
    (
        "P19_SOURCE_OF_TRUTH_STAGE_APPROVED",
        "P19_SOURCE_OF_TRUTH_STAGE",
        "source-of-truth stage is not approved as dual-read compare only",
    ),
    (
        "P19_REPLAY_BUDGET_APPROVED",
        "P19_REPLAY_BUDGET",
        "replay/backfill budget is not approved",
    ),
    (
        "P19_RETENTION_QUARANTINE_POLICY_APPROVED",
        "P19_RETENTION_QUARANTINE_POLICY",
        "retention/quarantine/data residency policy is not approved",
    ),
)

REQUIRED_STOP_LINES = (
    "Do not create or wire scoped telemetry consumer runtime.",
    "Do not start production backfill, replay or shadow consumer.",
    "Do not perform production dual-read compare.",
    "Do not switch UsageFact to billing, quota or cost authority.",
    "Do not change `/v1/admin/usage` from pure read.",
    "Do not trigger ingest from client GET.",
    "Do not use per-event before/after full-table `COUNT` as ingest success criteria.",
    "Do not map unknown tenant/project/environment/agent/revision/endpoint to default/global.",
    "Do not move content/body across retention or data residency boundary.",
    "Do not replay from the beginning without bounded replay budget.",
)
REQUIRED_ADR_TERMS = (
    "partition/order/idempotency/checkpoint/DLQ/replay/scope/quarantine/retention/rollback",
    "source_system + source_event_id",
    "schema_version",
    "transform_version",
    "price_version",
    "superseding/versioned projection",
    "one active fact/projection per source identity",
    "source identity collision",
    "lease/fencing",
    "poison message",
    "tenant_id",
    "project_id",
    "environment_id",
    "agent_id",
    "revision_id",
    "endpoint_id",
    "price_catalog_ref",
    "source_event_time",
    "prompt",
    "response",
    "tool args",
    "RAG chunk",
    "IM message",
    "PII",
    "secret",
    "internal path",
    "dual-read compare",
    "UsageLedger remains authority",
    "GET writes = 0",
    "GET per-event COUNT = 0",
    "consumer_lag",
    "duplicate_count",
    "quarantine_count",
    "dlq_count",
    "replay_count",
)
REQUIRED_SPRINT_TERMS = (
    "P20 remains the earliest point",
    "source_system + source_event_id",
    "duplicate facts or duplicate charges",
    "quarantine/DLQ",
    "GET writes = 0",
    "per-event COUNT = 0",
    "P20 admission",
    "old UsageLedger remains authority",
)


@dataclass(frozen=True)
class P19Blocker:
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
    prefix = f"APPROVAL_CONFIRMED::{marker}"
    for line in text.splitlines():
        if not line.startswith(prefix):
            continue
        owner_match = re.search(r"(?:^|\s)owner=([^\s]+)", line)
        if not owner_match:
            continue
        owner = owner_match.group(1)
        if "<" in line or ">" in line or owner.lower() in {"todo", "tbd", "placeholder"}:
            continue
        return True
    return False


def _missing_terms(text: str, terms: tuple[str, ...]) -> list[str]:
    return [term for term in terms if term not in text]


def _existing_runtime_files() -> list[str]:
    return [_rel(path) for path in P19_RUNTIME_CANDIDATE_FILES if path.exists()]


def _existing_required_proof_files() -> list[str]:
    return [_rel(path) for path in P19_REQUIRED_PROOF_FILES if path.exists()]


def _missing_required_proof_files() -> list[str]:
    return [_rel(path) for path in P19_REQUIRED_PROOF_FILES if not path.exists()]


def _admin_usage_segment(main_text: str) -> str:
    marker = '@app.get("/v1/admin/usage")'
    start = main_text.find(marker)
    if start < 0:
        return ""
    next_route = main_text.find("\n@app.", start + len(marker))
    return main_text[start:] if next_route < 0 else main_text[start:next_route]


def audit_usage_static(main_text: str, usage_ledger_text: str) -> dict[str, Any]:
    segment = _admin_usage_segment(main_text)
    usage_get_present = bool(segment)
    usage_get_readonly = (
        usage_get_present
        and "_USAGE_LEDGER.query" in segment
        and '"write_on_read": False' in segment
        and "ingest_events" not in segment
        and "record_event" not in segment
        and ".count(" not in segment
        and "count()" not in segment
    )
    legacy_ingest_count_debt = (
        "def ingest_events" in usage_ledger_text
        and "before = self.count()" in usage_ledger_text
        and "after = self.count()" in usage_ledger_text
    )
    return {
        "usage_get_present": usage_get_present,
        "usage_get_readonly": usage_get_readonly,
        "legacy_ingest_count_debt": legacy_ingest_count_debt,
    }


def audit_preflight_texts(
    p19_sprint_text: str,
    p19_adr_text: str,
    p18_report: dict[str, Any],
    p11_report: dict[str, Any],
    p14_report: dict[str, Any],
    usage_static: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P19Blocker] = []
    combined_text = p19_sprint_text + "\n" + p19_adr_text

    if not _implementation_allowed(p18_report):
        blockers.append(
            P19Blocker(
                id="P18_SCHEMA_EMITTER",
                status=str(_summary(p18_report).get("preflight_status", "unknown")),
                reason="P18 schema/emitter is not stable enough for consumer implementation",
            )
        )
    if not _implementation_allowed(p11_report):
        blockers.append(
            P19Blocker(
                id="P11_REPOSITORY_CONTRACT",
                status=str(_summary(p11_report).get("preflight_status", "unknown")),
                reason="P11 repository contract is not ready",
            )
        )
    if not _implementation_allowed(p14_report):
        blockers.append(
            P19Blocker(
                id="P14_CANONICAL_ID_MAP",
                status=str(_summary(p14_report).get("preflight_status", "unknown")),
                reason="P14 canonical ID map/backfill baseline is not ready",
            )
        )
    for marker, blocker_id, reason in REQUIRED_APPROVAL_MARKERS:
        if not _approval_confirmed(combined_text, marker):
            blockers.append(P19Blocker(id=blocker_id, status="missing_signed_marker", reason=reason))

    authority_switch_marker = _approval_confirmed(combined_text, "P19_USAGEFACT_AUTHORITY_SWITCH_APPROVED")
    if authority_switch_marker:
        errors.append("P19 must not approve UsageFact authority switch; this is a P20+ decision")

    if not usage_static.get("usage_get_readonly"):
        errors.append("/v1/admin/usage static audit failed: GET path must remain pure read without ingest/count")

    if blockers:
        if "preflight blocked" not in p19_sprint_text:
            errors.append("P19 sprint doc must explicitly record preflight blocked while prerequisites are missing")
        for stop_line in REQUIRED_STOP_LINES:
            if stop_line not in p19_sprint_text:
                errors.append(f"P19 sprint doc missing stop-line constraint: {stop_line}")
        missing_adr = _missing_terms(p19_adr_text, REQUIRED_ADR_TERMS)
        if missing_adr:
            errors.append(f"P19 ADR missing terms: {', '.join(missing_adr)}")
        missing_sprint = _missing_terms(p19_sprint_text, REQUIRED_SPRINT_TERMS)
        if missing_sprint:
            errors.append(f"P19 sprint doc missing terms: {', '.join(missing_sprint)}")
    else:
        warnings.append("P19 dependencies appear ready; runtime implementation and production use still require separate evidence")

    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": "ready_for_consumer_implementation" if not blockers else "blocked_preflight_only",
        "implementation_allowed": not blockers,
        "dual_read_compare_allowed": False if blockers else True,
        "usage_authority_switch_allowed": False,
        "authority_switch_marker_present": authority_switch_marker,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p19_sprint_text = _read_required(P19_SPRINT, errors)
    p19_adr_text = _read_required(P19_ADR, errors)
    main_text = _read_required(GATEWAY_MAIN, errors)
    usage_ledger_text = _read_required(USAGE_LEDGER, errors)
    p18_report = p18.audit_repo()
    p11_report = p11.audit_repo()
    p14_report = p14.audit_repo()
    usage_static = audit_usage_static(main_text, usage_ledger_text)
    preflight = audit_preflight_texts(
        p19_sprint_text,
        p19_adr_text,
        p18_report,
        p11_report,
        p14_report,
        usage_static,
    )
    errors.extend(preflight["errors"])
    runtime_files = _existing_runtime_files()
    proof_files = _existing_required_proof_files()
    missing_proof_files = _missing_required_proof_files()
    if preflight["preflight_status"] != "ready_for_consumer_implementation" and runtime_files:
        errors.append("P19 consumer/runtime files exist while prerequisites are missing: " + ", ".join(runtime_files))
    if preflight["preflight_status"] == "ready_for_consumer_implementation" and missing_proof_files:
        errors.append("P19 required proof files are missing: " + ", ".join(missing_proof_files))
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_allowed": preflight["implementation_allowed"],
        "implementation_status": "core_modules_present" if not missing_proof_files else "ready_missing_core_modules",
        "dual_read_compare_allowed": preflight["dual_read_compare_allowed"],
        "usage_authority_switch_allowed": preflight["usage_authority_switch_allowed"],
        "blocker_count": len(preflight["blockers"]),
        "runtime_file_count": len(runtime_files),
        "proof_file_count": len(proof_files),
        "required_proof_file_count": len(P19_REQUIRED_PROOF_FILES),
        "p18_preflight_status": _summary(p18_report).get("preflight_status"),
        "p11_preflight_status": _summary(p11_report).get("preflight_status"),
        "p14_preflight_status": _summary(p14_report).get("preflight_status"),
        "usage_get_readonly": usage_static.get("usage_get_readonly"),
        "legacy_ingest_count_debt": usage_static.get("legacy_ingest_count_debt"),
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": preflight["warnings"],
        "blockers": preflight["blockers"],
        "usage_static": usage_static,
        "runtime_files": runtime_files,
        "proof_files": proof_files,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P19 telemetry consumer preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P18/P11/P14 and P19 approvals allow consumer implementation",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P19 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P19 consumer implementation is not approved because prerequisites are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
