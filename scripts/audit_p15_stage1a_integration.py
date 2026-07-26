"""P15 Stage 1a integration preflight gate.

This script is read-only. It prevents Stage 1a integration runtime, dependency
facts collection and P16 wiring from starting before P10-P14 have independent
passing evidence.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import scripts.audit_p10_identity_scope_authz as p10
import scripts.audit_p11_cursor_repository as p11
import scripts.audit_p12_operation_outbox as p12
import scripts.audit_p13_registry_identity as p13
import scripts.audit_p14_migration_cutover as p14


ROOT = Path(__file__).resolve().parents[1]
P15_SPRINT = ROOT / "docs" / "sprints" / "sprint-50-cpv2-p15-stage1a-integration-gate.md"

P15_CANDIDATE_RUNTIME_MODULES = (
    ROOT / "app" / "gateway" / "stage1a_integration.py",
    ROOT / "app" / "gateway" / "dependency_facts.py",
    ROOT / "app" / "observability" / "dependency_facts.py",
    ROOT / "web" / "apps" / "web-antd" / "src" / "api" / "superagent" / "controlV2Generated.ts",
)
REQUIRED_IMPLEMENTATION_SYMBOLS = {
    ROOT / "app" / "gateway" / "stage1a_integration.py": (
        "Stage1aIntegrationProof",
        "canonical path",
        "IdentityContext",
        "ResourceScope",
        "VersionSelector",
        "QueryContext",
        "authorize(subject, action, resource, scope)",
        "DTO or RFC7807 typed error",
        "request_id",
        "trace_id",
        "scope trace",
        "operation replay",
        "legacy adapter fallback",
    ),
    ROOT / "app" / "gateway" / "dependency_facts.py": (
        "DependencyFactsPolicy",
        "versioned facts",
        "scoped facts",
        "coverage metadata",
        "as_of",
        "/health",
        "/ready",
        "Doctor",
        "release gate",
        "mandatory dependency/capability",
        "typed unsupported",
    ),
    ROOT / "app" / "observability" / "dependency_facts.py": (
        "DependencyFactsMetrics",
        "no tenant/PII/high-cardinality scope labels",
        "coverage",
        "freshness",
        "contract_version",
    ),
    ROOT / "web" / "apps" / "web-antd" / "src" / "api" / "superagent" / "controlV2Generated.ts": (
        "generated client boundary",
        "cursor token pass-through",
        "RFC7807 typed errors",
        "allowed_actions",
        "denied_actions",
        "operation replay",
        "public/redacted content DTO boundary",
    ),
}
REQUIRED_STOP_LINES = (
    "Do not enable new v2 write traffic.",
    "Do not wire P16 Registry UI to Stage 1a interfaces.",
    "Do not create a temporary adapter to mask contract mismatch.",
    "Do not change OpenAPI or opening parameters without P09 superseding ADR.",
    "Do not implement Dependency Facts collector runtime before P10–P14 integration contracts are ready.",
    "Do not expose dependency details from `/health`; `/health` remains minimal liveness.",
)
REQUIRED_MATRIX_TERMS = (
    "Requirement → artifact → test → dashboard → rollback",
    "canonical request path",
    "repository list semantics",
    "command side effects",
    "registry identity",
    "migration/cutover",
    "Dependency Facts",
    "request_id",
    "trace_id",
    "scope trace",
    "rollback",
)
REQUIRED_CONTRACT_TERMS = (
    "canonical path",
    "IdentityContext",
    "ResourceScope / VersionSelector / QueryContext",
    "authorize(subject, action, resource, scope)",
    "DTO or RFC7807 typed error",
    "OpenAPI breaking diff",
    "cursor token pass-through",
    "operation replay",
    "content DTO",
)
REQUIRED_FACTS_TERMS = (
    "versioned facts",
    "scoped facts",
    "coverage metadata",
    "as_of",
    "/health",
    "/ready",
    "Doctor",
    "release gate",
    "mandatory dependency/capability",
    "typed unsupported",
)
REQUIRED_SUPPORT_TERMS = (
    "Stage 1a support matrix",
    "Identity/Scope/Authz",
    "Cursor/Repository",
    "Operation/Outbox/Audit/Effect",
    "Registry/ID map",
    "Migration/cutover",
    "P16 Registry UI",
    "P18 telemetry",
)


@dataclass(frozen=True)
class P15Blocker:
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


def _existing_runtime_modules() -> list[str]:
    return [_rel(path) for path in P15_CANDIDATE_RUNTIME_MODULES if path.exists()]


def _audit_runtime_modules() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    modules: list[str] = []
    for path, symbols in REQUIRED_IMPLEMENTATION_SYMBOLS.items():
        if not path.exists():
            errors.append(f"P15 missing runtime module: {_rel(path)}")
            continue
        text = path.read_text(encoding="utf-8")
        modules.append(_rel(path))
        if "import app.gateway.main" in text or "from app.gateway import main" in text or "from app.gateway.main import" in text:
            errors.append(f"P15 runtime module must not import gateway main: {_rel(path)}")
        for symbol in symbols:
            if symbol not in text:
                errors.append(f"P15 runtime module {_rel(path)} missing symbol/term: {symbol}")
    return errors, modules


def _dependency_blocker(epic: str, report: dict[str, Any], reason: str) -> P15Blocker | None:
    summary = report.get("summary", {})
    if summary.get("implementation_allowed"):
        return None
    return P15Blocker(
        id=f"{epic}_NOT_READY",
        status=str(summary.get("preflight_status", "unknown")),
        reason=reason,
    )


def audit_preflight_text(
    p15_sprint_text: str,
    p10_report: dict[str, Any],
    p11_report: dict[str, Any],
    p12_report: dict[str, Any],
    p13_report: dict[str, Any],
    p14_report: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P15Blocker] = []
    for maybe in (
        _dependency_blocker("P10", p10_report, "P10 Identity/Scope/Authz has no independent passing evidence"),
        _dependency_blocker("P11", p11_report, "P11 Cursor/Repository has no independent passing evidence"),
        _dependency_blocker("P12", p12_report, "P12 Operation/Outbox/Audit/Effect has no independent passing evidence"),
        _dependency_blocker("P13", p13_report, "P13 Registry/Identity has no independent passing evidence"),
        _dependency_blocker("P14", p14_report, "P14 Migration/Dual-read-write has no independent passing evidence"),
    ):
        if maybe is not None:
            blockers.append(maybe)
    if "STAGE1A_INTEGRATION_ENV_FROZEN" not in p15_sprint_text:
        blockers.append(
            P15Blocker(
                id="INTEGRATION_ENV",
                status="missing_frozen_schema_client_migration_snapshot",
                reason="schema/client version and migration snapshot are not frozen",
            )
        )
    if "DEPENDENCY_FACTS_POLICY_APPROVED" not in p15_sprint_text:
        blockers.append(
            P15Blocker(
                id="DEPENDENCY_FACTS_POLICY",
                status="missing_policy_approval",
                reason="Dependency Facts policy is not approved",
            )
        )
    if blockers:
        if "preflight blocked" not in p15_sprint_text:
            errors.append("P15 sprint doc must explicitly record preflight blocked while dependencies are missing")
        for term in REQUIRED_STOP_LINES:
            if term not in p15_sprint_text:
                errors.append(f"P15 sprint doc missing stop-line constraint: {term}")
        for term in REQUIRED_MATRIX_TERMS:
            if term not in p15_sprint_text:
                errors.append(f"P15 sprint doc missing integration matrix term: {term}")
        for term in REQUIRED_CONTRACT_TERMS:
            if term not in p15_sprint_text:
                errors.append(f"P15 sprint doc missing contract path/client term: {term}")
        for term in REQUIRED_FACTS_TERMS:
            if term not in p15_sprint_text:
                errors.append(f"P15 sprint doc missing dependency facts term: {term}")
        for term in REQUIRED_SUPPORT_TERMS:
            if term not in p15_sprint_text:
                errors.append(f"P15 sprint doc missing support matrix term: {term}")
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": "ready_for_implementation" if not blockers else "blocked_missing_stage1a_evidence",
        "implementation_allowed": not blockers,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p15_sprint_text = _read_required(P15_SPRINT, errors)
    p10_report = p10.audit_repo()
    p11_report = p11.audit_repo()
    p12_report = p12.audit_repo()
    p13_report = p13.audit_repo()
    p14_report = p14.audit_repo()
    preflight = audit_preflight_text(p15_sprint_text, p10_report, p11_report, p12_report, p13_report, p14_report)
    errors.extend(preflight["errors"])
    runtime_modules = _existing_runtime_modules()
    if preflight["preflight_status"] != "ready_for_implementation" and runtime_modules:
        errors.append("P15 integration/runtime modules exist while dependencies are missing: " + ", ".join(runtime_modules))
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
        "required_runtime_module_count": len(P15_CANDIDATE_RUNTIME_MODULES),
        "p10_preflight_status": p10_report.get("summary", {}).get("preflight_status"),
        "p11_preflight_status": p11_report.get("summary", {}).get("preflight_status"),
        "p12_preflight_status": p12_report.get("summary", {}).get("preflight_status"),
        "p13_preflight_status": p13_report.get("summary", {}).get("preflight_status"),
        "p14_preflight_status": p14_report.get("summary", {}).get("preflight_status"),
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": preflight["warnings"],
        "blockers": preflight["blockers"],
        "runtime_modules": runtime_modules,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P15 Stage 1a integration preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P10-P14 and Stage 1a integration policy allow implementation to start",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P15 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P15 implementation is not approved because Stage 1a dependencies are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
