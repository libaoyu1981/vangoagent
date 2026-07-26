"""P18 Telemetry/OTel GenAI preflight gate.

This script is read-only. It prevents runtime emitter wiring, production
double-send, telemetry backend freeze and capacity/cost claims before P10/P13,
P14 and B-03/B-04/B-07/B-08 approvals are available.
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
import scripts.audit_p13_registry_identity as p13
import scripts.audit_p14_migration_cutover as p14


ROOT = Path(__file__).resolve().parents[1]
P09_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p09-stage1a-adr-decision-log-2026-07-12.md"
P18_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p18-telemetry-adr-2026-07-12.md"
P18_SPRINT = ROOT / "docs" / "sprints" / "sprint-53-cpv2-p18-telemetry-capacity-emitter.md"
P00_CAPACITY = ROOT / "docs" / "runbooks" / "superagent-control-plane-v2-p00-capacity-and-quality-baseline-2026-07-11.md"

APPROVED_STATUS = "approved_for_implementation"
BLOCKING_STATUS_MARKERS = (
    "candidate_not_approved_for_implementation",
    "blocked_pending",
    "reserved_for_",
    "not_approved_for_implementation",
)
P18_SCHEMA_SPIKE_PROOF_FILES = (
    ROOT / "app" / "observability" / "telemetry_schema.py",
    ROOT / "app" / "observability" / "telemetry_envelope.py",
    ROOT / "app" / "observability" / "telemetry_redaction.py",
    ROOT / "app" / "observability" / "runtime_emitter.py",
)
P18_FORBIDDEN_RUNTIME_FILES = (
    ROOT / "app" / "observability" / "otel_genai_emitter.py",
    ROOT / "app" / "observability" / "telemetry_emitter.py",
    ROOT / "app" / "observability" / "telemetry_backend.py",
    ROOT / "vango_harness" / "telemetry",
    ROOT / "vango_harness" / "middleware" / "otel_emitter.py",
    ROOT / "scripts" / "p18_telemetry_benchmark.py",
)

REQUIRED_DECISIONS = ("B-03", "B-04", "B-07", "B-08")

REQUIRED_SPRINT_STOP_LINES = (
    "Do not wire a production runtime OTel emitter.",
    "Only isolated schema/emitter proof modules may be created; they must not import or call production runtime paths.",
    "Do not enable production double-send.",
    "Do not freeze telemetry backend, store, collector, sampling, retention, data residency or unit-cost budget.",
    "Do not migrate UsageFact authority or billing authority.",
    "Do not copy prompt/response/tool args/RAG chunk/IM/message/body content into telemetry attributes or metric labels.",
    "Do not use `100/1k/10k/100k` test points as real capacity targets.",
    "Do not fabricate endpoint/deployment/session/environment relationships.",
    "Do not treat dropped/unsupported/no_telemetry as zero.",
    "Do not make emitter failure block the runtime.",
)
REQUIRED_PROOF_TERMS = (
    "SCHEMA_SPIKE_ONLY = True",
    "PRODUCTION_DOUBLE_SEND_ALLOWED = False",
    "PRODUCTION_BACKEND_WRITES_ALLOWED = False",
    "RUN_EVENTS_REMAINS_AUTHORITATIVE = True",
    "synthetic_local_only",
    "feature_flag_enabled: bool = False",
)
REQUIRED_ADR_TERMS = (
    "OpenTelemetry GenAI semantic conventions",
    "open-telemetry/semantic-conventions-genai",
    "no GitHub releases or tags",
    "Schema URL TODO",
    "OTEL_GENAI_SEMCONV_SNAPSHOT_APPROVED",
    "execution_context_type",
    "agent",
    "model",
    "tool",
    "mcp",
    "rag",
    "handoff",
    "guardrail",
    "Vango namespace allowlist",
    "gen_ai.operation.name",
    "gen_ai.usage.input_tokens",
    "gen_ai.response.time_to_first_chunk",
    "prompt",
    "response",
    "tool args",
    "RAG chunk",
    "IM message",
    "PII",
    "secret",
    "internal path",
    "content_ref",
    "feature flag default off",
    "batch/queue/backpressure/drop/timeout",
    "coverage/lag/error/overhead",
    "run_events authoritative append",
    "100/1k/10k/100k test points are only test points",
)
REQUIRED_ENVELOPE_TERMS = (
    "tenant_id",
    "project_id",
    "environment_id",
    "agent_id",
    "revision_id",
    "evaluated_artifact_ref",
    "run_id",
    "trace_id",
    "span_id",
    "parent_span_id",
    "link_span_ids",
    "timestamp",
    "endpoint_id",
    "deployment_id",
    "session_id",
    "shadow_replay",
)
REQUIRED_CONTEXT_TERMS = (
    "endpoint_request",
    "playground",
    "offline_eval",
    "background_job",
    "webhook",
    "scheduled_automation",
    "im_dispatch",
    "shadow_replay",
    "migration_replay",
    "local_dev",
)
REQUIRED_CAPACITY_TERMS = (
    "CPU/memory",
    "latency",
    "event bytes",
    "cardinality",
    "sampling",
    "double-send",
    "backend lag",
    "unit cost",
    "Automatic stop thresholds",
)


@dataclass(frozen=True)
class DecisionState:
    decision_id: str
    status: str
    row: str


@dataclass(frozen=True)
class P18Blocker:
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
            return DecisionState(decision_id, marker, row)
    return DecisionState(decision_id, "not_approved_for_implementation", row)


def _existing_forbidden_runtime_files() -> list[str]:
    return [_rel(path) for path in P18_FORBIDDEN_RUNTIME_FILES if path.exists()]


def _existing_schema_spike_files() -> list[str]:
    return [_rel(path) for path in P18_SCHEMA_SPIKE_PROOF_FILES if path.exists()]


def _missing_schema_spike_files() -> list[str]:
    return [_rel(path) for path in P18_SCHEMA_SPIKE_PROOF_FILES if not path.exists()]


def _proof_file_errors() -> list[str]:
    errors: list[str] = []
    if missing := _missing_schema_spike_files():
        errors.append("P18 schema/emitter proof files are missing: " + ", ".join(missing))
        return errors
    combined = "\n".join(path.read_text(encoding="utf-8") for path in P18_SCHEMA_SPIKE_PROOF_FILES)
    for term in REQUIRED_PROOF_TERMS:
        if term not in combined:
            errors.append(f"P18 schema/emitter proof missing safety marker: {term}")
    forbidden_terms = (
        "record_run_event(",
        "requests.post(",
        "httpx.post(",
        "aiohttp",
        "opentelemetry.exporter",
    )
    for term in forbidden_terms:
        if term in combined:
            errors.append(f"P18 schema/emitter proof must not call production/exporter path: {term}")
    return errors


def _implementation_allowed(report: dict[str, Any]) -> bool:
    return bool(_summary(report).get("implementation_allowed"))


def _missing_terms(text: str, terms: tuple[str, ...]) -> list[str]:
    return [term for term in terms if term not in text]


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


def audit_preflight_texts(
    p18_sprint_text: str,
    p18_adr_text: str,
    p09_adr_text: str,
    p00_capacity_text: str,
    p10_report: dict[str, Any],
    p13_report: dict[str, Any],
    p14_report: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P18Blocker] = []
    combined_text = p18_sprint_text + "\n" + p18_adr_text

    if not _implementation_allowed(p10_report):
        blockers.append(
            P18Blocker(
                id="P10_CANONICAL_IDENTITY_SCOPE",
                status=str(_summary(p10_report).get("preflight_status", "unknown")),
                reason="P10 canonical identity/scope/environment contract is not ready",
            )
        )
    if not _implementation_allowed(p13_report):
        blockers.append(
            P18Blocker(
                id="P13_CANONICAL_ENV_REVISION",
                status=str(_summary(p13_report).get("preflight_status", "unknown")),
                reason="P13 environment/agent/revision identity is not ready",
            )
        )
    if not _implementation_allowed(p14_report):
        blockers.append(
            P18Blocker(
                id="P14_CANONICAL_ID_MAP",
                status=str(_summary(p14_report).get("preflight_status", "unknown")),
                reason="P14 canonical ID map is not ready; production double-send must remain closed",
            )
        )

    decisions = [_decision_state(p09_adr_text, decision_id) for decision_id in REQUIRED_DECISIONS]
    for decision in decisions:
        if decision.status != APPROVED_STATUS:
            reason = {
                "B-03": "Telemetry backend is not approved",
                "B-04": "Evaluation/Observability schema and budget interface is not approved",
                "B-07": "Telemetry retention/data residency/legal hold/delete SLA is not approved",
                "B-08": "Capacity/cost envelope is not approved",
            }.get(decision.decision_id, "decision is not approved")
            blockers.append(P18Blocker(id=decision.decision_id.replace("-", "_"), status=decision.status, reason=reason))

    b08_non_production_benchmark_approved = _approval_confirmed(combined_text, "B08_CAPACITY_COST_ENVELOPE_APPROVED")
    if ("待测" in p00_capacity_text or "待批准" in p00_capacity_text) and not b08_non_production_benchmark_approved:
        blockers.append(
            P18Blocker(
                id="P00_CAPACITY_COST_BASELINE",
                status="pending_measurement_or_approval",
                reason="P00 capacity/cost table still contains 待测/待批准",
            )
        )

    marker_requirements = (
        (
            "P18_TELEMETRY_ADR_APPROVED_FOR_IMPLEMENTATION",
            "P18_TELEMETRY_ADR",
            "Telemetry ADR is not approved for implementation",
        ),
        (
            "OTEL_GENAI_SEMCONV_SNAPSHOT_APPROVED",
            "OTEL_GENAI_VERSION",
            "OTel GenAI semantic convention snapshot is not approved",
        ),
        (
            "B04_EVAL_OBSERVABILITY_INTERFACE_APPROVED",
            "B04_EVAL_OBS_INTERFACE",
            "Evaluation/Observability interface marker is missing",
        ),
        (
            "P18_CAPACITY_BENCHMARK_APPROVED",
            "P18_CAPACITY_BENCHMARK",
            "capacity benchmark and auto-stop thresholds are not approved",
        ),
    )
    for marker, blocker_id, reason in marker_requirements:
        if not _approval_confirmed(combined_text, marker):
            blockers.append(P18Blocker(id=blocker_id, status="missing_signed_marker", reason=reason))

    production_double_send_allowed = (
        not blockers
        and _approval_confirmed(combined_text, "P14_CANONICAL_ID_MAP_READY")
        and _approval_confirmed(combined_text, "P18_PRODUCTION_DOUBLE_SEND_APPROVED")
    )

    if blockers:
        if "preflight blocked" not in p18_sprint_text:
            errors.append("P18 sprint doc must explicitly record preflight blocked while prerequisites are missing")
        for stop_line in REQUIRED_SPRINT_STOP_LINES:
            if stop_line not in p18_sprint_text:
                errors.append(f"P18 sprint doc missing stop-line constraint: {stop_line}")
        for label, terms, text in (
            ("ADR", REQUIRED_ADR_TERMS, p18_adr_text),
            ("envelope", REQUIRED_ENVELOPE_TERMS, p18_adr_text),
            ("execution context", REQUIRED_CONTEXT_TERMS, p18_adr_text + "\n" + p18_sprint_text),
            ("capacity/cost", REQUIRED_CAPACITY_TERMS, p18_adr_text + "\n" + p18_sprint_text),
        ):
            missing = _missing_terms(text, terms)
            if missing:
                errors.append(f"P18 {label} missing terms: {', '.join(missing)}")
    else:
        warnings.append("P18 prerequisites appear ready; production double-send still requires separate approval")

    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "decisions": [asdict(item) for item in decisions],
        "preflight_status": "ready_for_isolated_emitter_implementation" if not blockers else "blocked_schema_spike_only",
        "implementation_allowed": not blockers,
        "schema_spike_allowed": True,
        "production_double_send_allowed": production_double_send_allowed,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p18_sprint_text = _read_required(P18_SPRINT, errors)
    p18_adr_text = _read_required(P18_ADR, errors)
    p09_adr_text = _read_required(P09_ADR, errors)
    p00_capacity_text = _read_required(P00_CAPACITY, errors)
    p10_report = p10.audit_repo()
    p13_report = p13.audit_repo()
    p14_report = p14.audit_repo()
    preflight = audit_preflight_texts(
        p18_sprint_text,
        p18_adr_text,
        p09_adr_text,
        p00_capacity_text,
        p10_report,
        p13_report,
        p14_report,
    )
    errors.extend(preflight["errors"])
    forbidden_runtime_files = _existing_forbidden_runtime_files()
    if forbidden_runtime_files:
        errors.append(
            "P18 forbidden runtime/backend/exporter files exist while prerequisites are missing: "
            + ", ".join(forbidden_runtime_files)
        )
    errors.extend(_proof_file_errors())
    proof_files = _existing_schema_spike_files()
    missing_proof_files = _missing_schema_spike_files()
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_allowed": preflight["implementation_allowed"],
        "schema_spike_allowed": preflight["schema_spike_allowed"],
        "schema_spike_status": "schema_spike_present" if proof_files and not missing_proof_files else "schema_spike_missing",
        "production_double_send_allowed": preflight["production_double_send_allowed"],
        "blocker_count": len(preflight["blockers"]),
        "runtime_file_count": len(forbidden_runtime_files),
        "proof_file_count": len(proof_files),
        "required_proof_file_count": len(P18_SCHEMA_SPIKE_PROOF_FILES),
        "p10_preflight_status": _summary(p10_report).get("preflight_status"),
        "p13_preflight_status": _summary(p13_report).get("preflight_status"),
        "p14_preflight_status": _summary(p14_report).get("preflight_status"),
        "b03_status": next((item["status"] for item in preflight["decisions"] if item["decision_id"] == "B-03"), "missing"),
        "b04_status": next((item["status"] for item in preflight["decisions"] if item["decision_id"] == "B-04"), "missing"),
        "b07_status": next((item["status"] for item in preflight["decisions"] if item["decision_id"] == "B-07"), "missing"),
        "b08_status": next((item["status"] for item in preflight["decisions"] if item["decision_id"] == "B-08"), "missing"),
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": preflight["warnings"],
        "blockers": preflight["blockers"],
        "decisions": preflight["decisions"],
        "runtime_files": forbidden_runtime_files,
        "proof_files": proof_files,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P18 telemetry preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless signed dependencies allow P18 isolated emitter implementation to start",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P18 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P18 emitter implementation is not approved because telemetry prerequisites are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
