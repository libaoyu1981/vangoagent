"""P16 Workspace/Portfolio preflight gate.

This script is read-only. It prevents P16 UI/runtime wiring from starting before
P03 baseline, P15 Stage 1a contract Gate and trusted Registry/membership
evidence are available.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import scripts.audit_p13_registry_identity as p13
import scripts.audit_p15_stage1a_integration as p15


ROOT = Path(__file__).resolve().parents[1]
P16_SPRINT = ROOT / "docs" / "sprints" / "sprint-51-cpv2-p16-workspace-portfolio-shell.md"

P16_CANDIDATE_RUNTIME_FILES = (
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "workspace-v2",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "routes" / "workspacePortfolio.ts",
    ROOT / "app" / "gateway" / "workspace_portfolio.py",
)
REQUIRED_IMPLEMENTATION_SYMBOLS = {
    ROOT / "app" / "gateway" / "workspace_portfolio.py": (
        "WorkspacePortfolioProof",
        "Portfolio API",
        "P13 Registry / P15 Stage 1a approved read contract",
        "ProjectControlShell",
        "AgentLifecycleShell",
        "Context Bar",
        "compatibility summary",
        "legacy redirect",
        "unsupported",
        "no_telemetry",
        "not_applicable",
        "router records",
        "PROJECT_META",
        "static fixtures",
    ),
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "workspace-v2" / "index.ts": (
        "/workspace page",
        "Portfolio API",
        "ProjectControlShell",
        "AgentLifecycleShell",
        "Context Bar",
        "compatibility summary",
        "control_v2_enabled",
        "legacy redirect",
        "unsupported",
        "no_telemetry",
        "not_applicable",
        "Chat chunk dependency false",
        "P13 Registry / P15 Stage 1a approved read contract",
    ),
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "routes" / "workspacePortfolio.ts": (
        "WorkspacePortfolioV2",
        "hash history",
        "canonical route",
        "legacy redirect",
        "control_v2_enabled",
        "ProjectControlShell",
        "AgentLifecycleShell",
        "Context Bar",
    ),
}
REQUIRED_STOP_LINES = (
    "Do not use router records, `PROJECT_META`, legacy Workspace metadata or static fixtures as v2 Portfolio authority.",
    "Do not build P16 runtime UI before P15 Stage 1a contract Gate passes.",
    "Do not wire P16 to untrusted Project Registry/backfill/membership.",
    "Do not expose Revision, Endpoint, quality, cost or alert fields as real data before their contracts are ready.",
    "Do not use fixed version strings, fake zero KPI, static no-alert state or fixture-only summaries.",
    "Do not switch hash history to clean history.",
    "Do not put Chat inside Control or make Chat load Control chunks.",
)
REQUIRED_MATRIX_TERMS = (
    "Candidate page / route / API / flag matrix",
    "Portfolio API",
    "`/workspace` page",
    "canonical route",
    "ProjectControlShell",
    "AgentLifecycleShell",
    "Context Bar",
    "compatibility summary",
    "`control_v2_enabled`",
    "legacy redirect",
)
REQUIRED_STATE_TERMS = (
    "Candidate state matrix",
    "health",
    "approvals / tasks",
    "SecretRef",
    "basic runs",
    "Revision / Endpoint",
    "quality / cost / alerts",
    "platform totals",
    "unsupported",
    "no_telemetry",
    "not_applicable",
)
REQUIRED_LEGACY_TERMS = (
    "`/superagent/control/*?project=`",
    "legacy project key / slug",
    "hash bookmark",
    "tabbar",
    "old global profile storage",
)
REQUIRED_P17_TERMS = (
    "P08 Pilot-ready",
    "P02 network/ingress/ACL evidence",
    "P16 is not production or pilot approval",
)


@dataclass(frozen=True)
class P16Blocker:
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


def _existing_runtime_files() -> list[str]:
    return [_rel(path) for path in P16_CANDIDATE_RUNTIME_FILES if path.exists()]


def _audit_runtime_files() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    runtime_files = _existing_runtime_files()
    for path, symbols in REQUIRED_IMPLEMENTATION_SYMBOLS.items():
        if not path.exists():
            errors.append(f"P16 missing runtime proof file: {_rel(path)}")
            continue
        text = path.read_text(encoding="utf-8")
        if "import app.gateway.main" in text or "from app.gateway import main" in text or "from app.gateway.main import" in text:
            errors.append(f"P16 runtime proof must not import gateway main: {_rel(path)}")
        if "web/apps/web-antd/src/views/superagent/chat" in text or "useChatStream" in text:
            errors.append(f"P16 runtime proof must not import Chat/SSE client: {_rel(path)}")
        for symbol in symbols:
            if symbol not in text:
                errors.append(f"P16 runtime proof {_rel(path)} missing symbol/term: {symbol}")
    return errors, runtime_files


def _p03_report() -> dict[str, Any]:
    # Importing this audit script is safe: it is a static file audit and does not
    # import gateway runtime or initialize persistence.
    import scripts.audit_p03_control_v2 as p03

    return p03.audit_repo(ROOT)


def audit_preflight_text(
    p16_sprint_text: str,
    p03_report: dict[str, Any],
    p15_report: dict[str, Any],
    p13_report: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P16Blocker] = []
    p03_summary = p03_report.get("summary", {})
    if not p03_summary.get("ok"):
        blockers.append(
            P16Blocker(
                id="P03_BASELINE",
                status="failed",
                reason="P03 read-only shell/runtime baseline is not green",
            )
        )
    if not p15_report.get("summary", {}).get("implementation_allowed"):
        blockers.append(
            P16Blocker(
                id="P15_STAGE1A_GATE",
                status=str(p15_report.get("summary", {}).get("preflight_status", "unknown")),
                reason="P15 Stage 1a contract Gate has no passing evidence",
            )
        )
    if not p13_report.get("summary", {}).get("implementation_allowed"):
        blockers.append(
            P16Blocker(
                id="P13_REGISTRY_TRUST",
                status=str(p13_report.get("summary", {}).get("preflight_status", "unknown")),
                reason="Project Registry/backfill/membership is not trusted",
            )
        )
    if "P16_WORKSPACE_PORTFOLIO_BUILD_APPROVED" not in p16_sprint_text:
        blockers.append(
            P16Blocker(
                id="P16_BUILD_APPROVAL",
                status="missing_build_scope_approval",
                reason="P16 page/route/API/flag/legacy mapping build scope is not approved",
            )
        )
    if blockers:
        if "preflight blocked" not in p16_sprint_text:
            errors.append("P16 sprint doc must explicitly record preflight blocked while dependencies are missing")
        for term in REQUIRED_STOP_LINES:
            if term not in p16_sprint_text:
                errors.append(f"P16 sprint doc missing stop-line constraint: {term}")
        for term in REQUIRED_MATRIX_TERMS:
            if term not in p16_sprint_text:
                errors.append(f"P16 sprint doc missing page/route/API/flag term: {term}")
        for term in REQUIRED_STATE_TERMS:
            if term not in p16_sprint_text:
                errors.append(f"P16 sprint doc missing state matrix term: {term}")
        for term in REQUIRED_LEGACY_TERMS:
            if term not in p16_sprint_text:
                errors.append(f"P16 sprint doc missing legacy mapping term: {term}")
        for term in REQUIRED_P17_TERMS:
            if term not in p16_sprint_text:
                errors.append(f"P16 sprint doc missing P17 boundary term: {term}")
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": "ready_for_implementation" if not blockers else "blocked_missing_stage1a_or_registry",
        "implementation_allowed": not blockers,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p16_sprint_text = _read_required(P16_SPRINT, errors)
    p03_report = _p03_report()
    p15_report = p15.audit_repo()
    p13_report = p13.audit_repo()
    preflight = audit_preflight_text(p16_sprint_text, p03_report, p15_report, p13_report)
    errors.extend(preflight["errors"])
    runtime_files = _existing_runtime_files()
    if preflight["preflight_status"] != "ready_for_implementation" and runtime_files:
        # P03 control-v2 skeleton is allowed; P16-specific paths are not.
        errors.append("P16 runtime files exist while dependencies are missing: " + ", ".join(runtime_files))
    implementation_status = "not_started"
    if preflight["preflight_status"] == "ready_for_implementation":
        runtime_errors, runtime_files = _audit_runtime_files()
        errors.extend(runtime_errors)
        implementation_status = "core_modules_present" if not runtime_errors else "core_modules_incomplete"
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_allowed": preflight["implementation_allowed"],
        "implementation_status": implementation_status,
        "blocker_count": len(preflight["blockers"]),
        "runtime_file_count": len(runtime_files),
        "required_runtime_file_count": len(P16_CANDIDATE_RUNTIME_FILES),
        "p03_ok": bool(p03_report.get("summary", {}).get("ok")),
        "p15_preflight_status": p15_report.get("summary", {}).get("preflight_status"),
        "p13_preflight_status": p13_report.get("summary", {}).get("preflight_status"),
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": preflight["warnings"],
        "blockers": preflight["blockers"],
        "runtime_files": runtime_files,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P16 Workspace Portfolio preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P03/P15/P13 allow P16 implementation to start",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P16 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P16 implementation is not approved because P15 or Registry is not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
