"""P11 cursor/repository preflight gate.

This script is side-effect-free. It validates that P11 either has the P10
canonical subject/scope/authz foundation required to start implementation or is
explicitly blocked before cursor/repository runtime changes are made.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import scripts.audit_p10_identity_scope_authz as p10


ROOT = Path(__file__).resolve().parents[1]
P11_SPRINT = ROOT / "docs" / "sprints" / "sprint-46-cpv2-p11-cursor-repository-contract.md"

P11_CANDIDATE_RUNTIME_MODULES = (
    ROOT / "app" / "persistence" / "cursor.py",
    ROOT / "app" / "persistence" / "repository_contract.py",
    ROOT / "app" / "persistence" / "capabilities.py",
    ROOT / "app" / "persistence" / "list_contract.py",
)
REQUIRED_IMPLEMENTATION_SYMBOLS = {
    ROOT / "app" / "persistence" / "cursor.py": (
        "CursorCodec",
        "CursorBinding",
        "CursorError",
        "decode_and_validate",
    ),
    ROOT / "app" / "persistence" / "repository_contract.py": (
        "RepositoryListContract",
        "InMemoryCursorRepository",
        "FixedWindowListAdapter",
    ),
    ROOT / "app" / "persistence" / "capabilities.py": (
        "RepositoryCapabilityManifest",
        "RepositoryCapabilityError",
        "mandatory_capabilities",
        "optional_capabilities",
    ),
    ROOT / "app" / "persistence" / "list_contract.py": (
        "ListRequest",
        "ListEnvelope",
        "FixedWindowEnvelope",
        "effective_filter_digest",
    ),
}
REQUIRED_BLOCKED_TERMS = (
    "preflight blocked",
    "P10 canonical subject",
    "ResourceScope",
    "authorization contract",
    "Do not implement opaque cursor runtime before P10 canonical subject/scope/authz is stable.",
    "Do not switch SQLite/PG/dual-write production primary.",
    "Do not silently fallback when mandatory or optional repository capability is missing.",
    "fixed-window",
    "window_limit/window_order/truncated",
)
REQUIRED_CONTRACT_TERMS = (
    "Repository capability manifest",
    "mandatory_capabilities",
    "optional_capabilities",
    "RepositoryCapabilityError",
    "Cursor token payload",
    "MAC-signed",
    "subject_id",
    "credential_or_capability_version",
    "effective_filter_digest",
    "tie_breaker",
    "contract_version",
    "List envelope",
    "items",
    "next_cursor",
    "has_more",
    "as_of",
    "effective_filters",
)
REQUIRED_DOMAIN_TERMS = (
    "runs",
    "run events",
    "approvals",
    "audit/evidence",
    "automation runs",
    "IM events/dispatch/receipts",
    "memory review",
    "usage",
)


@dataclass(frozen=True)
class P11Blocker:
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
    return [_rel(path) for path in P11_CANDIDATE_RUNTIME_MODULES if path.exists()]


def _audit_runtime_modules() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    modules: list[str] = []
    for path, symbols in REQUIRED_IMPLEMENTATION_SYMBOLS.items():
        if not path.exists():
            errors.append(f"P11 missing runtime module: {_rel(path)}")
            continue
        text = path.read_text(encoding="utf-8")
        modules.append(_rel(path))
        if "import app.gateway.main" in text or "from app.gateway import main" in text or "from app.gateway.main import" in text:
            errors.append(f"P11 runtime module must not import gateway main: {_rel(path)}")
        for symbol in symbols:
            if symbol not in text:
                errors.append(f"P11 runtime module {_rel(path)} missing symbol/term: {symbol}")
    return errors, modules


def audit_preflight_text(p11_sprint_text: str, p10_report: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P11Blocker] = []
    p10_summary = p10_report.get("summary", {})
    if not p10_summary.get("implementation_allowed"):
        blockers.append(
            P11Blocker(
                id="P10_CANONICAL_CONTRACT",
                status=str(p10_summary.get("preflight_status", "unknown")),
                reason="P10 canonical subject/scope/authz contract is not implementation-ready",
            )
        )
    if blockers:
        for term in REQUIRED_BLOCKED_TERMS:
            if term not in p11_sprint_text:
                errors.append(f"P11 sprint doc missing blocked preflight term: {term}")
        for term in REQUIRED_CONTRACT_TERMS:
            if term not in p11_sprint_text:
                errors.append(f"P11 sprint doc missing candidate contract term: {term}")
        for term in REQUIRED_DOMAIN_TERMS:
            if term not in p11_sprint_text:
                errors.append(f"P11 sprint doc missing domain coverage term: {term}")
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": "ready_for_implementation" if not blockers else "blocked_by_p10",
        "implementation_allowed": not blockers,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p11_sprint_text = _read_required(P11_SPRINT, errors)
    p10_report = p10.audit_repo()
    preflight = audit_preflight_text(p11_sprint_text, p10_report)
    errors.extend(preflight["errors"])
    runtime_modules = _existing_runtime_modules()
    if preflight["preflight_status"] == "blocked_by_p10" and runtime_modules:
        errors.append("P11 runtime modules exist while P10 is not ready: " + ", ".join(runtime_modules))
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
        "required_runtime_module_count": len(P11_CANDIDATE_RUNTIME_MODULES),
        "p10_preflight_status": p10_report.get("summary", {}).get("preflight_status"),
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": preflight["warnings"],
        "blockers": preflight["blockers"],
        "p10_summary": p10_report.get("summary", {}),
        "runtime_modules": runtime_modules,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P11 cursor/repository preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P10 allows P11 cursor/repository implementation to start",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P11 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P11 implementation is not approved because P10 is not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
