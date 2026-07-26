"""P21 Project/Agent Overview Read Model preflight gate.

This script is read-only. It prevents overview read-model runtime, frontend
switching, shadow execution and cache wiring before P20/P16 and P21 approvals
are ready.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import scripts.audit_p16_workspace_portfolio as p16
import scripts.audit_p19_telemetry_consumer as p19
import scripts.audit_p20_rollup_retention_backup as p20


ROOT = Path(__file__).resolve().parents[1]
P21_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p21-overview-read-model-adr-2026-07-12.md"
P21_SPRINT = ROOT / "docs" / "sprints" / "sprint-56-cpv2-p21-overview-read-model-shadow.md"
GATEWAY_MAIN = ROOT / "app" / "gateway" / "main.py"
USAGE_LEDGER = ROOT / "app" / "observability" / "usage_ledger.py"
CONTROL_DATA = ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control" / "useSuperAgentControlData.ts"

P21_RUNTIME_CANDIDATE_FILES = (
    ROOT / "app" / "gateway" / "overview_read_model.py",
    ROOT / "app" / "observability" / "overview_read_model.py",
    ROOT / "app" / "persistence" / "overview_read_model_repo.py",
    ROOT / "app" / "persistence" / "overview_cache_repo.py",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "api" / "overviewReadModel.ts",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "routes" / "overviewReadModel.ts",
    ROOT / "scripts" / "p21_overview_shadow.py",
    ROOT / "scripts" / "p21_overview_benchmark.py",
)
P21_REQUIRED_PROOF_FILES = (
    ROOT / "app" / "gateway" / "overview_read_model.py",
    ROOT / "app" / "observability" / "overview_read_model.py",
    ROOT / "app" / "persistence" / "overview_read_model_repo.py",
)

REQUIRED_APPROVAL_MARKERS = (
    (
        "P21_PROJECT_AGENT_OVERVIEW_CONTRACT_APPROVED",
        "P21_PROJECT_AGENT_OVERVIEW_CONTRACT",
        "Project/Agent Overview contract is not approved",
    ),
    (
        "P21_SOURCE_WINDOW_TIMEOUT_POLICY_APPROVED",
        "P21_SOURCE_WINDOW_TIMEOUT_POLICY",
        "source/window/timeout/partial policy is not approved",
    ),
    (
        "P21_CACHE_SHADOW_POLICY_APPROVED",
        "P21_CACHE_SHADOW_POLICY",
        "cache/shadow policy is not approved",
    ),
    (
        "P21_FRONTEND_FLAG_ROLLBACK_APPROVED",
        "P21_FRONTEND_FLAG_ROLLBACK",
        "frontend flag and rollback plan are not approved",
    ),
    (
        "P21_PERFORMANCE_BUDGET_APPROVED",
        "P21_PERFORMANCE_BUDGET",
        "performance budget is not approved",
    ),
)

REQUIRED_STOP_LINES = (
    "Do not create or wire Project/Agent Overview Read Model runtime.",
    "Do not switch `control_v2_overview_read_model` on by default.",
    "Do not perform GET ingest or scan 5,000 events.",
    "Do not connect a data source without canonical scope/window/watermark.",
    "Do not fill missing/no telemetry/unsupported/forbidden/stale/partial with zero.",
    "Do not hide shadow diff in the frontend.",
    "Do not let Project Overview implicitly select one Agent.",
    "Do not use cache keys that omit subject, capability version, scope, selector, window or contract.",
    "Do not put tenant/PII/high-cardinality values in metric labels.",
)
REQUIRED_ADR_TERMS = (
    "ProjectOverviewReadModel",
    "AgentOverviewReadModel",
    "canonical `resource_scope`",
    "version_selector",
    "requested_window",
    "timezone",
    "generated_at",
    "contract_version",
    "request_id",
    "trace_id",
    "value",
    "unit",
    "state",
    "as_of",
    "coverage",
    "sample_count",
    "denominator",
    "evaluator_version",
    "source",
    "watermark",
    "drilldown",
    "partial",
    "unsupported",
    "no_telemetry",
    "forbidden",
    "stale",
    "integrity_error",
    "risks",
    "todos",
    "incidents",
    "dependency_health",
    "source_errors",
    "limit",
    "has_more",
    "bounded Top-N",
    "GET ingest = 0",
    "5,000 event scan = 0",
    "ETag",
    "If-None-Match",
    "stampede protection",
    "subject",
    "capability version",
    "shadow",
    "missing-vs-zero",
    "Automatic stop",
)
REQUIRED_SPRINT_TERMS = (
    "P21 preflight blocked",
    "P20 rollup/storage",
    "P16 Overview/Portfolio additive contract",
    "`control_v2_overview_read_model`",
    "old compatibility summary",
    "shadow",
    "Project/Agent scope separation",
    "5,000 event scan = 0",
    "missing-vs-zero",
    "P22/P23/P27",
)


@dataclass(frozen=True)
class P21Blocker:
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
    return [_rel(path) for path in P21_RUNTIME_CANDIDATE_FILES if path.exists()]


def _existing_required_proof_files() -> list[str]:
    return [_rel(path) for path in P21_REQUIRED_PROOF_FILES if path.exists()]


def audit_static_safety(gateway_text: str, usage_ledger_text: str, control_data_text: str) -> dict[str, Any]:
    usage_static = p19.audit_usage_static(gateway_text, usage_ledger_text)
    overview_fanout_present = (
        "async function refreshOverview" in control_data_text
        and "Promise.allSettled" in control_data_text
        and "getGatewayHealth" in control_data_text
        and "getAdminControlStatus" in control_data_text
        and "overviewTruthState" in control_data_text
    )
    overview_read_model_flag_wired = "control_v2_overview_read_model" in (gateway_text + "\n" + control_data_text)
    return {
        **usage_static,
        "overview_fanout_present": overview_fanout_present,
        "overview_read_model_flag_wired": overview_read_model_flag_wired,
        "static_safe": bool(usage_static.get("usage_get_readonly") and overview_fanout_present),
    }


def audit_preflight_texts(
    p21_sprint_text: str,
    p21_adr_text: str,
    p20_report: dict[str, Any],
    p16_report: dict[str, Any],
    static_safety: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P21Blocker] = []
    combined_text = p21_sprint_text + "\n" + p21_adr_text

    if not _implementation_allowed(p20_report):
        blockers.append(
            P21Blocker(
                id="P20_ROLLUP_STORAGE_SLO",
                status=str(_summary(p20_report).get("preflight_status", "unknown")),
                reason="P20 rollup/storage watermark and SLO are not stable",
            )
        )
    if not _implementation_allowed(p16_report):
        blockers.append(
            P21Blocker(
                id="P16_OVERVIEW_PORTFOLIO_CONTRACT",
                status=str(_summary(p16_report).get("preflight_status", "unknown")),
                reason="P16 Overview/Portfolio additive contract is not frozen",
            )
        )
    for marker, blocker_id, reason in REQUIRED_APPROVAL_MARKERS:
        if not _approval_confirmed(combined_text, marker):
            blockers.append(P21Blocker(id=blocker_id, status="missing_signed_marker", reason=reason))

    if _approval_confirmed(combined_text, "P21_PRODUCTION_READ_MODEL_SWITCH_APPROVED"):
        errors.append("P21 must not approve production read-model switch; switch requires a separate controlled rollout")

    if not static_safety.get("static_safe"):
        errors.append("P21 static safety failed: usage GET must remain pure read and current overview compat path must be identifiable")

    if blockers:
        if "P21 preflight blocked" not in p21_sprint_text:
            errors.append("P21 sprint doc must explicitly record P21 preflight blocked while prerequisites are missing")
        for stop_line in REQUIRED_STOP_LINES:
            if stop_line not in p21_sprint_text:
                errors.append(f"P21 sprint doc missing stop-line constraint: {stop_line}")
        missing_adr = _missing_terms(p21_adr_text, REQUIRED_ADR_TERMS)
        if missing_adr:
            errors.append(f"P21 ADR missing terms: {', '.join(missing_adr)}")
        missing_sprint = _missing_terms(p21_sprint_text, REQUIRED_SPRINT_TERMS)
        if missing_sprint:
            errors.append(f"P21 sprint doc missing terms: {', '.join(missing_sprint)}")
    else:
        warnings.append("P21 dependencies appear ready; production switch still requires separate controlled rollout")

    ready = not blockers and not errors
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": "ready_for_overview_read_model_implementation" if ready else "blocked_preflight_only",
        "implementation_allowed": ready,
        "read_model_runtime_allowed": ready,
        "shadow_allowed": ready,
        "production_switch_allowed": False,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p21_sprint_text = _read_required(P21_SPRINT, errors)
    p21_adr_text = _read_required(P21_ADR, errors)
    gateway_text = _read_required(GATEWAY_MAIN, errors)
    usage_ledger_text = _read_required(USAGE_LEDGER, errors)
    control_data_text = _read_required(CONTROL_DATA, errors)
    p20_report = p20.audit_repo()
    p16_report = p16.audit_repo()
    static_safety = audit_static_safety(gateway_text, usage_ledger_text, control_data_text)
    preflight = audit_preflight_texts(
        p21_sprint_text,
        p21_adr_text,
        p20_report,
        p16_report,
        static_safety,
    )
    errors.extend(preflight["errors"])
    runtime_files = _existing_runtime_files()
    proof_files = _existing_required_proof_files()
    if preflight["preflight_status"] != "ready_for_overview_read_model_implementation" and runtime_files:
        errors.append("P21 overview read-model runtime files exist while prerequisites are missing: " + ", ".join(runtime_files))
    implementation_status = (
        "core_modules_present"
        if len(proof_files) == len(P21_REQUIRED_PROOF_FILES)
        else "ready_missing_core_modules"
    )
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_allowed": preflight["implementation_allowed"],
        "implementation_status": implementation_status if preflight["implementation_allowed"] else "blocked",
        "read_model_runtime_allowed": preflight["read_model_runtime_allowed"],
        "shadow_allowed": preflight["shadow_allowed"],
        "production_switch_allowed": preflight["production_switch_allowed"],
        "blocker_count": len(preflight["blockers"]),
        "runtime_file_count": len(runtime_files),
        "proof_file_count": len(proof_files),
        "required_proof_file_count": len(P21_REQUIRED_PROOF_FILES),
        "p20_preflight_status": _summary(p20_report).get("preflight_status"),
        "p16_preflight_status": _summary(p16_report).get("preflight_status"),
        "usage_get_readonly": static_safety.get("usage_get_readonly"),
        "overview_fanout_present": static_safety.get("overview_fanout_present"),
        "overview_read_model_flag_wired": static_safety.get("overview_read_model_flag_wired"),
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": preflight["warnings"],
        "blockers": preflight["blockers"],
        "static_safety": static_safety,
        "runtime_files": runtime_files,
        "proof_files": proof_files,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P21 Overview Read Model preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P20/P16 and P21 approvals allow implementation",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P21 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P21 Overview Read Model implementation is not approved because prerequisites are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
