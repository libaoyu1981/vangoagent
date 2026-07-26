"""P10 Identity/Scope/Authz preflight gate.

This gate is intentionally read-only. It validates whether P10 is allowed to
start implementation based on P09 A/B decision state and records a fail-closed
preflight block when approvals are missing. It does not import app.gateway.main
or any repository module.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parents[1]
P09_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p09-stage1a-adr-decision-log-2026-07-12.md"
P09_SPRINT = ROOT / "docs" / "sprints" / "sprint-44-cpv2-p09-stage1a-contract-freeze.md"
P10_SPRINT = ROOT / "docs" / "sprints" / "sprint-45-cpv2-p10-identity-scope-authz-core.md"

REQUIRED_A_APPROVALS = ("A-01", "A-02", "A-04")
REQUIRED_B_APPROVALS = ("B-01",)
APPROVED_STATUS = "approved_for_implementation"
BLOCKED_OR_CANDIDATE_MARKERS = (
    "candidate_not_approved_for_implementation",
    "blocked_pending_iam_security_spike",
    "blocked_pending",
)
P10_CANDIDATE_RUNTIME_MODULES = (
    ROOT / "app" / "gateway" / "identity_context.py",
    ROOT / "app" / "gateway" / "resource_scope.py",
    ROOT / "app" / "gateway" / "action_registry.py",
    ROOT / "app" / "gateway" / "authorization.py",
    ROOT / "app" / "gateway" / "legacy_scope_adapter.py",
)
REQUIRED_IMPLEMENTATION_SYMBOLS = {
    ROOT / "app" / "gateway" / "identity_context.py": (
        "IdentityContext",
        "DeploymentMode",
        "TenantMembership",
        "ProjectMembership",
        "build_identity_context_from_legacy_identity",
    ),
    ROOT / "app" / "gateway" / "resource_scope.py": (
        "ResourceScope",
        "VersionSelector",
        "QueryContext",
        "EnvironmentMode",
        "ResourceDto",
    ),
    ROOT / "app" / "gateway" / "action_registry.py": (
        "ActionDefinition",
        "ActionRegistry",
        "build_default_p10_action_registry",
    ),
    ROOT / "app" / "gateway" / "authorization.py": (
        "AuthorizationService",
        "authorize_before_read",
        "assert_requested_scope_subset",
    ),
    ROOT / "app" / "gateway" / "legacy_scope_adapter.py": (
        "LegacyScopeInput",
        "canonicalize_legacy_scope",
        "LegacyUsageRecorder",
    ),
}
REQUIRED_STOP_LINES = (
    "Do not switch v1 authoritative identity path.",
    "Do not remove or loosen the existing single-tenant compatibility adapter.",
    "Do not implement fake step-up, fake revocation, fake service identity, or wildcard capability support.",
    "Do not connect R3/R4 actions to new authorization semantics before per-action Gates pass.",
    "Do not relax P01 fail-close semantics for unknown tenant/project/profile/environment/resource.",
    "Do not introduce `workspace_id` as an authorization dimension.",
)
REQUIRED_MODULE_TERMS = (
    "identity_context.py",
    "resource_scope.py",
    "action_registry.py",
    "authorization.py",
    "legacy_scope_adapter.py",
)
REQUIRED_COMPAT_TERMS = (
    "config tenant fallback",
    "IdentityContext.tenant_memberships",
    "ResourceScope.tenant_id",
    "ResourceScope.project_id",
    "VersionSelector",
    "environment",
    "capability version",
    "normalized scope + selector + query + resource",
)


@dataclass(frozen=True)
class DecisionState:
    decision_id: str
    status: str
    row: str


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


def _decision_state(text: str, decision_id: str) -> DecisionState:
    row = _decision_row(text, decision_id)
    if not row:
        return DecisionState(decision_id, "missing", "")
    if APPROVED_STATUS in row and not any(marker in row for marker in BLOCKED_OR_CANDIDATE_MARKERS):
        return DecisionState(decision_id, APPROVED_STATUS, row)
    for marker in BLOCKED_OR_CANDIDATE_MARKERS:
        if marker in row:
            return DecisionState(decision_id, marker, row)
    return DecisionState(decision_id, "not_approved_for_implementation", row)


def _p09_signoff_state(p09_sprint_text: str) -> str:
    if not p09_sprint_text:
        return "missing"
    if "待 Owner 签署" in p09_sprint_text or "待签署" in p09_sprint_text or "待 Owner" in p09_sprint_text:
        return "pending_owner_signoff"
    if "approved_for_p10_input" in p09_sprint_text or "P09 signed" in p09_sprint_text:
        return "approved_for_p10_input"
    return "unknown_or_unsigned"


def audit_preflight_texts(p09_adr_text: str, p09_sprint_text: str, p10_sprint_text: str) -> dict[str, object]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[dict[str, str]] = []
    decisions: list[DecisionState] = []
    for decision_id in (*REQUIRED_A_APPROVALS, *REQUIRED_B_APPROVALS):
        state = _decision_state(p09_adr_text, decision_id)
        decisions.append(state)
        if state.status != APPROVED_STATUS:
            blockers.append(
                {
                    "id": decision_id,
                    "status": state.status,
                    "reason": f"{decision_id} is not approved_for_implementation",
                }
            )
    signoff = _p09_signoff_state(p09_sprint_text)
    if signoff != "approved_for_p10_input":
        blockers.append(
            {
                "id": "P09_SIGNOFF",
                "status": signoff,
                "reason": "P09 sprint artifacts are not signed as P10 input",
            }
        )
    if blockers:
        if "preflight blocked" not in p10_sprint_text:
            errors.append("P10 sprint doc must explicitly record preflight blocked while approvals are missing")
        for stop_line in REQUIRED_STOP_LINES:
            if stop_line not in p10_sprint_text:
                errors.append(f"P10 sprint doc missing stop-line constraint: {stop_line}")
        for term in REQUIRED_MODULE_TERMS:
            if term not in p10_sprint_text:
                errors.append(f"P10 sprint doc missing candidate module boundary term: {term}")
        for term in REQUIRED_COMPAT_TERMS:
            if term not in p10_sprint_text:
                errors.append(f"P10 sprint doc missing migration/compatibility term: {term}")
    else:
        warnings.append("P10 preflight approvals appear ready; implementation evidence is still required separately")
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": blockers,
        "decisions": [asdict(item) for item in decisions],
        "p09_signoff": signoff,
        "implementation_allowed": not blockers,
        "preflight_status": "ready_for_implementation" if not blockers else "blocked_missing_approval",
    }


def _existing_runtime_modules() -> list[str]:
    return [_rel(path) for path in P10_CANDIDATE_RUNTIME_MODULES if path.exists()]


def _audit_runtime_modules(implementation_allowed: bool) -> tuple[list[str], list[str], dict[str, object]]:
    errors: list[str] = []
    warnings: list[str] = []
    stats: dict[str, object] = {"required_module_count": len(REQUIRED_IMPLEMENTATION_SYMBOLS)}
    if not implementation_allowed:
        return errors, warnings, stats
    for path, symbols in REQUIRED_IMPLEMENTATION_SYMBOLS.items():
        if not path.exists():
            errors.append(f"P10 implementation module missing after approval: {_rel(path)}")
            continue
        text = path.read_text(encoding="utf-8")
        if re.search(r"^\s*(?:from\s+app\.gateway\.main\b|import\s+app\.gateway\.main\b)", text, re.MULTILINE):
            errors.append(f"P10 module must not import app.gateway.main: {_rel(path)}")
        for symbol in symbols:
            if symbol not in text:
                errors.append(f"P10 module {_rel(path)} missing required symbol: {symbol}")
    return errors, warnings, stats


def audit_repo() -> dict[str, object]:
    errors: list[str] = []
    p09_adr_text = _read_required(P09_ADR, errors)
    p09_sprint_text = _read_required(P09_SPRINT, errors)
    p10_sprint_text = _read_required(P10_SPRINT, errors)
    preflight = audit_preflight_texts(p09_adr_text, p09_sprint_text, p10_sprint_text)
    errors.extend(preflight["errors"])  # type: ignore[arg-type]
    runtime_modules = _existing_runtime_modules()
    if preflight["preflight_status"] == "blocked_missing_approval" and runtime_modules:
        errors.append(
            "P10 runtime modules exist while approvals are missing: " + ", ".join(runtime_modules)
        )
    runtime_errors, runtime_warnings, runtime_stats = _audit_runtime_modules(bool(preflight["implementation_allowed"]))
    errors.extend(runtime_errors)
    warnings = list(preflight["warnings"])  # type: ignore[arg-type]
    if (
        preflight["implementation_allowed"]
        and not runtime_errors
        and len(runtime_modules) == runtime_stats["required_module_count"]
    ):
        warnings = [warning for warning in warnings if "implementation evidence" not in warning]
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_allowed": preflight["implementation_allowed"],
        "blocker_count": len(preflight["blockers"]),  # type: ignore[arg-type]
        "runtime_module_count": len(runtime_modules),
        "required_runtime_module_count": runtime_stats["required_module_count"],
        "implementation_status": (
            "core_modules_present" if not runtime_errors and preflight["implementation_allowed"] else "preflight_only"
        ),
        "p09_signoff": preflight["p09_signoff"],
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": [*warnings, *runtime_warnings],
        "blockers": preflight["blockers"],
        "decisions": preflight["decisions"],
        "runtime_modules": runtime_modules,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P10 Identity/Scope/Authz preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless approvals allow P10 implementation to start",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P10 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:  # type: ignore[index]
        print("P10 implementation is not approved by preflight decisions", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
