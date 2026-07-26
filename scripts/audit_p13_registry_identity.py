"""P13 registry/environment/agent identity preflight gate.

This gate is read-only. It ensures P13 does not create authoritative registry
IDs before P10/P11/P12 contracts and object ADR approvals are available.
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


ROOT = Path(__file__).resolve().parents[1]
P13_SPRINT = ROOT / "docs" / "sprints" / "sprint-48-cpv2-p13-registry-environment-agent-identity.md"

P13_CANDIDATE_RUNTIME_MODULES = (
    ROOT / "app" / "control_registry",
    ROOT / "app" / "persistence" / "project_registry.py",
    ROOT / "app" / "persistence" / "environment_registry.py",
    ROOT / "app" / "persistence" / "agent_registry.py",
    ROOT / "app" / "persistence" / "deployment_registry.py",
)
REQUIRED_IMPLEMENTATION_SYMBOLS = {
    ROOT / "app" / "control_registry" / "__init__.py": (
        "ImportPreviewReport",
        "IdMappingRecord",
        "quarantine",
        "OBJECT_ADR_APPROVED_FOR_IMPLEMENTATION",
    ),
    ROOT / "app" / "persistence" / "project_registry.py": (
        "ProjectRecord",
        "InMemoryProjectRegistry",
        "legacy_project_key",
        "workspace_id",
    ),
    ROOT / "app" / "persistence" / "environment_registry.py": (
        "EnvironmentRecord",
        "EnvironmentBinding",
        "environment_mode",
        "shared writable namespace",
    ),
    ROOT / "app" / "persistence" / "agent_registry.py": (
        "AgentRecord",
        "RevisionRecord",
        "bootstrap_revision",
        "profile_key",
    ),
    ROOT / "app" / "persistence" / "deployment_registry.py": (
        "DeploymentRecord",
        "EndpointRecord",
        "TrafficPolicyRecord",
        "revision_id",
    ),
}
REQUIRED_STOP_LINES = (
    "Do not generate authoritative `project_id`, `environment_id`, `agent_id`, `revision_id`, `deployment_id` or `endpoint_id`.",
    "Do not switch registry new-write or new-read flags.",
    "Do not use `app/projects/base.py::ProjectRegistry` as persistent Control Plane registry.",
    "Do not infer ID from display name, slug, route alias or legacy profile name.",
    "Do not backfill unknown owner/scope/environment to default/global.",
    "Do not treat empty environment as shared writable namespace.",
)
REQUIRED_SCHEMA_TERMS = (
    "Project Registry",
    "immutable `project_id`",
    "Environment and Binding",
    "environment_mode",
    "Memory namespace",
    "Knowledge uses immutable snapshot/index binding",
    "Agent, Revision, Deployment, Endpoint",
    "Long-lived Agent identity",
    "Immutable Revision",
    "Deployment = revision + environment",
    "Endpoint belongs to environment",
    "Traffic Policy",
)
REQUIRED_MAPPING_TERMS = (
    "legacy_project_key → project_id",
    "profile_key → agent_id",
    "created_by operation",
    "audit reference",
    "quarantine",
    "mappable",
    "conflict",
    "blocked",
)
REQUIRED_COMPAT_TERMS = (
    "app/projects/base.py::ProjectRegistry",
    "PROJECT_META",
    "Workspace UI",
    "Chat project/profile state",
    "external ID alias only",
    "no `workspace_id`",
)


@dataclass(frozen=True)
class P13Blocker:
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


def _module_exists(path: Path) -> bool:
    return path.exists()


def _existing_runtime_modules() -> list[str]:
    return [_rel(path) for path in P13_CANDIDATE_RUNTIME_MODULES if _module_exists(path)]


def _audit_runtime_modules() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    modules: list[str] = []
    for path, symbols in REQUIRED_IMPLEMENTATION_SYMBOLS.items():
        if not path.exists():
            errors.append(f"P13 missing runtime module: {_rel(path)}")
            continue
        text = path.read_text(encoding="utf-8")
        modules.append(_rel(path))
        if "import app.gateway.main" in text or "from app.gateway import main" in text or "from app.gateway.main import" in text:
            errors.append(f"P13 runtime module must not import gateway main: {_rel(path)}")
        for symbol in symbols:
            if symbol not in text:
                errors.append(f"P13 runtime module {_rel(path)} missing symbol/term: {symbol}")
    return errors, modules


def audit_preflight_text(p13_sprint_text: str, p10_report: dict[str, Any], p11_report: dict[str, Any], p12_report: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P13Blocker] = []
    if not p10_report.get("summary", {}).get("implementation_allowed"):
        blockers.append(
            P13Blocker(
                id="P10_CANONICAL_SCOPE_IDENTITY",
                status=str(p10_report.get("summary", {}).get("preflight_status", "unknown")),
                reason="P10 canonical scope/identity is not implementation-ready",
            )
        )
    if not p11_report.get("summary", {}).get("implementation_allowed"):
        blockers.append(
            P13Blocker(
                id="P11_LIST_CONTRACT",
                status=str(p11_report.get("summary", {}).get("preflight_status", "unknown")),
                reason="P11 list/cursor contract is not implementation-ready",
            )
        )
    if not p12_report.get("summary", {}).get("implementation_allowed"):
        blockers.append(
            P13Blocker(
                id="P12_OPERATION_WRITES",
                status=str(p12_report.get("summary", {}).get("preflight_status", "unknown")),
                reason="P12 operation contract is not implementation-ready for authoritative writes",
            )
        )
    if "OBJECT_ADR_APPROVED_FOR_IMPLEMENTATION" not in p13_sprint_text:
        blockers.append(
            P13Blocker(
                id="OBJECT_ADR",
                status="missing_signed_object_adr",
                reason="Project/Environment/Agent object ADR and ID map review are not signed",
            )
        )
    if blockers:
        if "preflight blocked" not in p13_sprint_text:
            errors.append("P13 sprint doc must explicitly record preflight blocked while dependencies are missing")
        for term in REQUIRED_STOP_LINES:
            if term not in p13_sprint_text:
                errors.append(f"P13 sprint doc missing stop-line constraint: {term}")
        for term in REQUIRED_SCHEMA_TERMS:
            if term not in p13_sprint_text:
                errors.append(f"P13 sprint doc missing schema/object term: {term}")
        for term in REQUIRED_MAPPING_TERMS:
            if term not in p13_sprint_text:
                errors.append(f"P13 sprint doc missing mapping/import-preview term: {term}")
        for term in REQUIRED_COMPAT_TERMS:
            if term not in p13_sprint_text:
                errors.append(f"P13 sprint doc missing compatibility term: {term}")
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": "ready_for_implementation" if not blockers else "blocked_missing_dependencies",
        "implementation_allowed": not blockers,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p13_sprint_text = _read_required(P13_SPRINT, errors)
    p10_report = p10.audit_repo()
    p11_report = p11.audit_repo()
    p12_report = p12.audit_repo()
    preflight = audit_preflight_text(p13_sprint_text, p10_report, p11_report, p12_report)
    errors.extend(preflight["errors"])
    runtime_modules = _existing_runtime_modules()
    if preflight["preflight_status"] != "ready_for_implementation" and runtime_modules:
        errors.append("P13 runtime modules exist while dependencies are missing: " + ", ".join(runtime_modules))
    implementation_status = "not_started"
    if preflight["preflight_status"] == "ready_for_implementation":
        runtime_errors, _symbol_modules = _audit_runtime_modules()
        errors.extend(runtime_errors)
        implementation_status = "core_modules_present" if not runtime_errors else "core_modules_incomplete"
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_allowed": preflight["implementation_allowed"],
        "implementation_status": implementation_status,
        "blocker_count": len(preflight["blockers"]),
        "runtime_module_count": len(runtime_modules),
        "required_runtime_module_count": len(P13_CANDIDATE_RUNTIME_MODULES),
        "p10_preflight_status": p10_report.get("summary", {}).get("preflight_status"),
        "p11_preflight_status": p11_report.get("summary", {}).get("preflight_status"),
        "p12_preflight_status": p12_report.get("summary", {}).get("preflight_status"),
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": preflight["warnings"],
        "blockers": preflight["blockers"],
        "runtime_modules": runtime_modules,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P13 registry identity preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P10/P11/P12/object ADR allow P13 implementation to start",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P13 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P13 implementation is not approved because dependencies or object ADR are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
