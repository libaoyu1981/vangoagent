"""P22 Session/Run/Trace/Span query and workbench preflight gate.

This script is read-only. It prevents trace query runtime, DAG/waterfall UI,
tail wiring, raw reveal/export and Dataset/Playground execution before P05,
P11, P14, P16 and P18-P21 prerequisites are ready.

Admission policy: P22 now follows the Sprint 34 roadmap sequence. The P22-R0
local implementation proof is admitted by ordered predecessor gates plus the
P22 ADR/sprint contract terms. It no longer requires six extra per-topic owner
markers before starting implementation. Production switching, raw reveal,
Dataset writes and Playground external send remain explicitly disallowed.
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
import scripts.audit_p16_workspace_portfolio as p16
import scripts.audit_p18_telemetry as p18
import scripts.audit_p19_telemetry_consumer as p19
import scripts.audit_p20_rollup_retention_backup as p20
import scripts.audit_p21_overview_read_model as p21


ROOT = Path(__file__).resolve().parents[1]
P22_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p22-trace-query-workbench-adr-2026-07-12.md"
P22_SPRINT = ROOT / "docs" / "sprints" / "sprint-57-cpv2-p22-trace-query-waterfall-workbench.md"
P05_RUN_ACCESS = ROOT / "app" / "gateway" / "run_access.py"
P05_TEST = ROOT / "tests" / "test_p05_run_access.py"
RUN_EVENT_REPO = ROOT / "app" / "persistence" / "run_event_repo.py"
CONTROL_API = ROOT / "web" / "apps" / "web-antd" / "src" / "api" / "superagent" / "control.ts"

P22_RUNTIME_CANDIDATE_FILES = (
    ROOT / "app" / "gateway" / "trace_query.py",
    ROOT / "app" / "observability" / "trace_query.py",
    ROOT / "app" / "persistence" / "trace_query_repo.py",
    ROOT / "app" / "persistence" / "trace_saved_view_repo.py",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "api" / "traceQueryClient.ts",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "views" / "project" / "traces" / "TraceWorkbench.vue",
    ROOT / "scripts" / "p22_trace_query_benchmark.py",
    ROOT / "scripts" / "p22_trace_mapping_reconcile.py",
)
P22_REQUIRED_PROOF_FILES = P22_RUNTIME_CANDIDATE_FILES

ADMISSION_POLICY = "roadmap_sequence"
CONTRACT_TOPICS = (
    "Session/Run/Trace/Span query schema",
    "legacy mapping/reconciliation",
    "DAG/link semantics",
    "content policy/deep link",
    "tail/history performance budget",
    "frontend virtualization/rollback",
)

REQUIRED_STOP_LINES = (
    "Do not create or wire Session/Run/Trace/Span query runtime.",
    "Do not switch `control_v2_trace_query` on by default.",
    "Do not present legacy run_events as complete Trace without mapping reconciliation.",
    "Do not infer retry/resume/handoff/DAG links from ID prefix or timestamp.",
    "Do not return all spans or payload bodies in one response.",
    "Do not mix realtime tail and historical query budgets.",
    "Do not read raw content before P05/P11 authorization and R1 reveal controls.",
    "Do not put raw content, prompt, response, tool args, RAG chunk, IM message, secret, PII or internal path in URL/log/telemetry/persistent cache.",
    "Do not create Dataset rows in P22; Dataset write remains P24.",
    "Do not allow Playground external send by default.",
)
REQUIRED_ADR_TERMS = (
    "SessionQuery",
    "RunQuery",
    "TraceQuery",
    "SpanQuery",
    "execution_context_type",
    "tenant",
    "project",
    "environment",
    "agent",
    "revision",
    "endpoint",
    "time window",
    "coverage",
    "legacy mapping",
    "ID map",
    "legacy adapter/quarantine",
    "parent trace",
    "child trace",
    "link trace",
    "retry",
    "resume",
    "handoff",
    "DAG cycle",
    "P11 cursor",
    "server filter/sort/saved view",
    "Deep links",
    "raw content",
    "segmented",
    "DAG summary segment",
    "waterfall segment",
    "span page segment",
    "span detail segment",
    "1k spans",
    "virtualization",
    "Tail requirements",
    "History requirements",
    "backpressure",
    "jitter/backoff",
    "R1 capability",
    "TTL",
    "read audit",
    "Add to Dataset",
    "P24",
    "Playground",
    "external send disabled",
    "query p95",
    "rows/chunks/cache",
)
REQUIRED_SPRINT_TERMS = (
    "control_v2_trace_query",
    "legacy adapter/quarantine",
    "P05 static evidence",
    "P11 cursor",
    "P14 ID mapping",
    "P18/P19/P20 telemetry chain",
    "P21 Overview/read-model context",
    "1k spans",
    "Dataset write remains P24",
    "Playground no external send",
)


@dataclass(frozen=True)
class P22Blocker:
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
    return [_rel(path) for path in P22_RUNTIME_CANDIDATE_FILES if path.exists()]


def _existing_required_proof_files() -> list[str]:
    return [_rel(path) for path in P22_REQUIRED_PROOF_FILES if path.exists()]


def _audit_runtime_proof_files() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    required_terms = {
        ROOT / "app" / "gateway" / "trace_query.py": (
            "CONTROL_V2_TRACE_QUERY_DEFAULT_ENABLED = False",
            "PRODUCTION_TRACE_QUERY_SWITCH_ALLOWED = False",
            "RAW_REVEAL_ALLOWED is False",
            "DATASET_WRITE_ALLOWED is False",
            "PLAYGROUND_EXTERNAL_SEND_ALLOWED is False",
            "TraceQueryService",
        ),
        ROOT / "app" / "observability" / "trace_query.py": (
            "TRACE_QUERY_CONTRACT_VERSION",
            "TraceSegmentKind",
            "TraceSegmentRequest",
            "build_trace_dag",
            "segment_trace",
            "safe_deep_link_params",
            "assert_no_sensitive_payload",
            "default_content_included",
        ),
        ROOT / "app" / "persistence" / "trace_query_repo.py": (
            "InMemoryTraceQueryRepository",
            "CursorCodec",
            "ListRequest",
            "reconcile_legacy_trace_mapping",
            "payload_read_count",
        ),
        ROOT / "app" / "persistence" / "trace_saved_view_repo.py": (
            "SavedTraceView",
            "InMemoryTraceSavedViewRepository",
            "safe_deep_link_params",
            "safe_cache_key",
        ),
        ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "api" / "traceQueryClient.ts": (
            "CONTROL_V2_TRACE_QUERY_DEFAULT_ENABLED = false",
            "TRACE_QUERY_PRODUCTION_SWITCH_ALLOWED = false",
            "TRACE_QUERY_RAW_REVEAL_ALLOWED = false",
            "TRACE_QUERY_DATASET_WRITE_ALLOWED = false",
            "TRACE_QUERY_PLAYGROUND_EXTERNAL_SEND_ALLOWED = false",
            "assertSafeTraceQuery",
        ),
        ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "views" / "project" / "traces" / "TraceWorkbench.vue": (
            "P22 Trace Workbench proof",
            "Dataset write remains P24",
            "Playground external send is disabled by default",
            "buildTraceDeepLink",
        ),
        ROOT / "scripts" / "p22_trace_query_benchmark.py": (
            "Read-only helper",
            "1000",
            "segment_trace",
        ),
        ROOT / "scripts" / "p22_trace_mapping_reconcile.py": (
            "read-only",
            "reconcile_legacy_trace_mapping",
            "does not",
        ),
    }
    for path, terms in required_terms.items():
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        missing = [term for term in terms if term not in text]
        if missing:
            errors.append(f"{_rel(path)} missing P22 proof terms: {', '.join(missing)}")
        if "app.gateway.main" in text:
            errors.append(f"{_rel(path)} must not depend on app.gateway.main")
    if len(_existing_required_proof_files()) != len(P22_REQUIRED_PROOF_FILES):
        warnings.append("P22 proof modules are not complete yet")
    return errors, warnings


def audit_static_safety(run_access_text: str, p05_test_text: str, run_event_repo_text: str, control_api_text: str) -> dict[str, Any]:
    p05_static_ok = all(
        term in run_access_text
        for term in (
            "RunAccessDescriptor",
            "content_access_policy",
            '"reveal_enabled": False',
            '"export_enabled": False',
            "fixed_window",
        )
    ) and all(
        term in p05_test_text
        for term in (
            "forbidden_before_payload_window_read",
            "mixed_owner",
            "unsupported_repository",
        )
    )
    legacy_run_event_debt = "list_recent_all" in run_event_repo_text or "5000" in run_event_repo_text
    existing_runs_adapter_present = "getRunEvents" in control_api_text and "getRunEvidence" in control_api_text
    trace_query_flag_wired = "control_v2_trace_query" in (control_api_text + "\n" + run_event_repo_text)
    return {
        "p05_static_ok": p05_static_ok,
        "legacy_run_event_debt": legacy_run_event_debt,
        "existing_runs_adapter_present": existing_runs_adapter_present,
        "trace_query_flag_wired": trace_query_flag_wired,
        "static_safe": p05_static_ok and existing_runs_adapter_present,
    }


def audit_preflight_texts(
    p22_sprint_text: str,
    p22_adr_text: str,
    p11_report: dict[str, Any],
    p14_report: dict[str, Any],
    p16_report: dict[str, Any],
    p18_report: dict[str, Any],
    p19_report: dict[str, Any],
    p20_report: dict[str, Any],
    p21_report: dict[str, Any],
    static_safety: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P22Blocker] = []
    combined_text = p22_sprint_text + "\n" + p22_adr_text

    if not static_safety.get("p05_static_ok"):
        blockers.append(P22Blocker("P05_RUN_ACCESS_STATIC", "missing_static_evidence", "P05 run access/redaction static evidence is missing"))
    dependency_reports = (
        ("P11_CURSOR", "P11 cursor/list contract is not ready", p11_report),
        ("P14_ID_MAPPING", "P14 ID mapping/reconciliation is not ready", p14_report),
        ("P16_PROJECT_AGENT_SHELL", "P16 Project/Agent Shell is not ready", p16_report),
        ("P18_TELEMETRY_SCHEMA", "P18 telemetry schema/emitter is not ready", p18_report),
        ("P19_TELEMETRY_CONSUMER", "P19 telemetry consumer is not ready", p19_report),
        ("P20_ROLLUP_STORAGE", "P20 rollup/storage is not ready", p20_report),
        ("P21_OVERVIEW_CONTEXT", "P21 Overview/read-model context is not ready or scoped out", p21_report),
    )
    for blocker_id, reason, report in dependency_reports:
        if not _implementation_allowed(report):
            blockers.append(
                P22Blocker(
                    id=blocker_id,
                    status=str(_summary(report).get("preflight_status", "unknown")),
                    reason=reason,
                )
            )
    for invalid_marker, message in (
        ("P22_PRODUCTION_TRACE_QUERY_SWITCH_APPROVED", "P22 must not approve production trace query switch"),
        ("P22_RAW_CONTENT_REVEAL_APPROVED", "P22 must not approve raw content reveal"),
        ("P22_DATASET_WRITE_APPROVED", "P22 must not approve Dataset write; this remains P24"),
        ("P22_PLAYGROUND_EXTERNAL_SEND_APPROVED", "P22 must not approve Playground external send"),
    ):
        if _approval_confirmed(combined_text, invalid_marker):
            errors.append(message)

    if static_safety.get("trace_query_flag_wired") and blockers:
        errors.append("control_v2_trace_query appears wired while P22 prerequisites are missing")
    if not static_safety.get("static_safe"):
        errors.append("P22 static safety failed: P05 static evidence or existing runs adapter is missing")

    missing_adr = _missing_terms(p22_adr_text, REQUIRED_ADR_TERMS)
    missing_sprint = _missing_terms(p22_sprint_text, REQUIRED_SPRINT_TERMS)
    missing_stop_lines = [stop_line for stop_line in REQUIRED_STOP_LINES if stop_line not in p22_sprint_text]
    if blockers:
        if "P22 preflight blocked" not in p22_sprint_text:
            errors.append("P22 sprint doc must explicitly record P22 preflight blocked while prerequisites are missing")
    if missing_stop_lines:
        errors.append(f"P22 sprint doc missing stop-line constraints: {', '.join(missing_stop_lines)}")
    if missing_adr:
        errors.append(f"P22 ADR missing terms: {', '.join(missing_adr)}")
    if missing_sprint:
        errors.append(f"P22 sprint doc missing terms: {', '.join(missing_sprint)}")
    if not blockers and not missing_adr and not missing_sprint and not missing_stop_lines:
        warnings.append("P22 follows roadmap-sequence admission; per-topic owner markers are not required for local R0 proof")
    if blockers:
        pass
    else:
        warnings.append("P22 dependencies appear ready; production switch/raw reveal/Dataset writes still require separate approvals")

    ready = not blockers and not errors
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": "ready_for_trace_query_implementation" if ready else "blocked_preflight_only",
        "implementation_allowed": ready,
        "trace_query_runtime_allowed": ready,
        "tail_allowed": ready,
        "raw_reveal_allowed": False,
        "dataset_write_allowed": False,
        "playground_external_send_allowed": False,
        "production_switch_allowed": False,
        "admission_policy": ADMISSION_POLICY,
        "contract_topics": CONTRACT_TOPICS,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p22_sprint_text = _read_required(P22_SPRINT, errors)
    p22_adr_text = _read_required(P22_ADR, errors)
    run_access_text = _read_required(P05_RUN_ACCESS, errors)
    p05_test_text = _read_required(P05_TEST, errors)
    run_event_repo_text = _read_required(RUN_EVENT_REPO, errors)
    control_api_text = _read_required(CONTROL_API, errors)
    p11_report = p11.audit_repo()
    p14_report = p14.audit_repo()
    p16_report = p16.audit_repo()
    p18_report = p18.audit_repo()
    p19_report = p19.audit_repo()
    p20_report = p20.audit_repo()
    p21_report = p21.audit_repo()
    static_safety = audit_static_safety(run_access_text, p05_test_text, run_event_repo_text, control_api_text)
    preflight = audit_preflight_texts(
        p22_sprint_text,
        p22_adr_text,
        p11_report,
        p14_report,
        p16_report,
        p18_report,
        p19_report,
        p20_report,
        p21_report,
        static_safety,
    )
    errors.extend(preflight["errors"])
    runtime_files = _existing_runtime_files()
    proof_files = _existing_required_proof_files()
    runtime_errors, runtime_warnings = _audit_runtime_proof_files()
    errors.extend(runtime_errors)
    if preflight["preflight_status"] != "ready_for_trace_query_implementation" and runtime_files:
        errors.append("P22 trace query runtime files exist while prerequisites are missing: " + ", ".join(runtime_files))
    implementation_status = (
        "core_modules_present"
        if len(proof_files) == len(P22_REQUIRED_PROOF_FILES)
        else "ready_missing_core_modules"
    )
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_allowed": preflight["implementation_allowed"],
        "implementation_status": implementation_status if preflight["implementation_allowed"] else "blocked",
        "trace_query_runtime_allowed": preflight["trace_query_runtime_allowed"],
        "tail_allowed": preflight["tail_allowed"],
        "raw_reveal_allowed": preflight["raw_reveal_allowed"],
        "dataset_write_allowed": preflight["dataset_write_allowed"],
        "playground_external_send_allowed": preflight["playground_external_send_allowed"],
        "production_switch_allowed": preflight["production_switch_allowed"],
        "admission_policy": preflight["admission_policy"],
        "required_signed_marker_count": 0,
        "contract_topic_count": len(preflight["contract_topics"]),
        "blocker_count": len(preflight["blockers"]),
        "runtime_file_count": len(runtime_files),
        "proof_file_count": len(proof_files),
        "required_proof_file_count": len(P22_REQUIRED_PROOF_FILES),
        "p05_static_ok": static_safety.get("p05_static_ok"),
        "p11_preflight_status": _summary(p11_report).get("preflight_status"),
        "p14_preflight_status": _summary(p14_report).get("preflight_status"),
        "p16_preflight_status": _summary(p16_report).get("preflight_status"),
        "p18_preflight_status": _summary(p18_report).get("preflight_status"),
        "p19_preflight_status": _summary(p19_report).get("preflight_status"),
        "p20_preflight_status": _summary(p20_report).get("preflight_status"),
        "p21_preflight_status": _summary(p21_report).get("preflight_status"),
        "legacy_run_event_debt": static_safety.get("legacy_run_event_debt"),
        "existing_runs_adapter_present": static_safety.get("existing_runs_adapter_present"),
        "trace_query_flag_wired": static_safety.get("trace_query_flag_wired"),
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": preflight["warnings"] + runtime_warnings,
        "blockers": preflight["blockers"],
        "static_safety": static_safety,
        "runtime_files": runtime_files,
        "proof_files": proof_files,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P22 Trace Query Workbench preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless all P22 dependencies and approvals allow implementation",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P22 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P22 Trace Query Workbench implementation is not approved because prerequisites are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
