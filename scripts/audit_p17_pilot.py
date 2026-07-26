"""P17 biao read-only pilot preflight gate.

This script is read-only. It prevents production pilot, shadow diff, RUM and
cohort flag enablement before P16/P08/P02/P15 gates and biao cohort approvals
are signed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import scripts.audit_p02_stage0n_acceptance as p02
import scripts.audit_p08_stage0_gates as p08
import scripts.audit_p13_registry_identity as p13
import scripts.audit_p14_migration_cutover as p14
import scripts.audit_p15_stage1a_integration as p15
import scripts.audit_p16_workspace_portfolio as p16


ROOT = Path(__file__).resolve().parents[1]
P17_SPRINT = ROOT / "docs" / "sprints" / "sprint-52-cpv2-p17-biao-readonly-pilot.md"
P17_SIGNOFF_PACKET = ROOT / "docs" / "sprints" / "sprint-52-cpv2-p17-biao-readonly-pilot-signoff-packet.md"

P17_CANDIDATE_RUNTIME_FILES = (
    ROOT / "scripts" / "p17_enable_pilot.py",
    ROOT / "scripts" / "p17_shadow_diff.py",
    ROOT / "app" / "gateway" / "pilot.py",
    ROOT / "app" / "gateway" / "biao_pilot.py",
    ROOT / "web" / "apps" / "web-antd" / "src" / "pilot",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "pilot",
)
P17_R0_REQUIRED_PROOF_FILES = (
    ROOT / "app" / "gateway" / "biao_pilot.py",
)
REQUIRED_PROOF_SYMBOLS = {
    ROOT / "app" / "gateway" / "biao_pilot.py": (
        "FeatureFlagPlan",
        "flag plan proof",
        "tenant/project/user scoped",
        "default off",
        "ExposureRecordProof",
        "exposure record proof",
        "frontend version",
        "backend version",
        "feature flag version",
        "route ID",
        "session ID",
        "request ID",
        "trace ID",
        "no content/body capture",
        "Shadow diff",
        "scope/state/as_of/missing-is-not-zero/stable order",
        "missing is not zero",
        "allowed_actions",
        "extra QPS/storage/write amplification",
        "RUMMetadataProof",
        "LCP",
        "INP",
        "CLS",
        "route-ready",
        "bundle/chunk",
        "critical request",
        "API p95/error/cancel/cache",
        "console/route error",
        "coverage/freshness",
        "AutoStopRollbackProof",
        "auto-stop/rollback proof",
        "cross-scope diff",
        "integrity error",
        "raw exposure",
        "forbidden action success",
        "disable cohort flag",
        "clear incompatible cache",
        "legacy hardened read-only path",
        "RUM evidence retention",
        "production_cohort_enabled",
    ),
}

P08_READY_VALUES = {
    "approved",
    "signed",
    "ready_for_pilot",
    "pilot_ready_signed",
}

REQUIRED_STOP_LINES = (
    "Do not enable `control_v2_enabled` for production users, tenant, project or cohort.",
    "Do not run production synthetic checks or RUM collection.",
    "Do not create production shadow diff traffic.",
    "Do not open any read/write action beyond its Per-action Gate.",
    "Do not relax tenant/project/environment isolation for single-project `biao`.",
    "Do not collect prompt/content/body/PII in exposure, shadow, RUM or trace evidence.",
)
REQUIRED_COHORT_TERMS = (
    "pilot project",
    "`biao`",
    "observation window",
    "cohort layers",
    "on-call owner",
    "privacy review",
    "rollback owner",
    "tenant/project/user",
    "default off",
)
REQUIRED_EXPOSURE_TERMS = (
    "frontend version",
    "backend version",
    "feature flag version",
    "route ID",
    "session ID",
    "request ID",
    "trace ID",
    "no content/body capture",
)
REQUIRED_SHADOW_TERMS = (
    "Shadow diff",
    "scope",
    "state",
    "`as_of`",
    "missing is not zero",
    "stable order",
    "`allowed_actions`",
    "extra QPS/storage/write amplification",
    "automatic stop",
)
REQUIRED_RUM_TERMS = (
    "LCP",
    "INP",
    "CLS",
    "route-ready",
    "bundle/chunk size",
    "critical request count",
    "API p95/error/cancel/cache",
    "console/route error",
    "coverage/freshness",
    "cold vs warm cache",
)
REQUIRED_ROLLBACK_TERMS = (
    "cross-scope diff",
    "integrity error",
    "raw exposure",
    "forbidden action success",
    "disable cohort flag",
    "clear incompatible cache",
    "legacy hardened read-only path",
)
REQUIRED_RUNBOOK_TERMS = (
    "flag disable",
    "legacy redirect rollback",
    "network deny",
    "adapter/primary rollback",
    "user communication",
    "RUM evidence retention",
    "30 seconds",
)


@dataclass(frozen=True)
class P17Blocker:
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


def _read_optional(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8")


def _existing_runtime_files() -> list[str]:
    return [_rel(path) for path in P17_CANDIDATE_RUNTIME_FILES if path.exists()]


def _audit_r0_proof_files() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    proof_files: list[str] = []
    for path in P17_R0_REQUIRED_PROOF_FILES:
        if not path.exists():
            errors.append(f"P17-R0 missing proof file: {_rel(path)}")
            continue
        proof_files.append(_rel(path))
        text = path.read_text(encoding="utf-8")
        if "import app.gateway.main" in text or "from app.gateway import main" in text or "from app.gateway.main import" in text:
            errors.append(f"P17-R0 proof file must not import gateway main: {_rel(path)}")
        for symbol in REQUIRED_PROOF_SYMBOLS.get(path, ()):
            if symbol not in text:
                errors.append(f"P17-R0 proof file {_rel(path)} missing symbol/term: {symbol}")
    return errors, proof_files


def _summary(report: dict[str, Any]) -> dict[str, Any]:
    summary = report.get("summary", {})
    return summary if isinstance(summary, dict) else {}


def _p08_ready(p08_report: dict[str, Any]) -> bool:
    summary = _summary(p08_report)
    return bool(summary.get("ok")) and str(summary.get("pilot_ready")) in P08_READY_VALUES


def _p02_ready(p02_report: dict[str, Any]) -> bool:
    return bool(_summary(p02_report).get("stage_b_ready"))


def _implementation_allowed(report: dict[str, Any]) -> bool:
    return bool(_summary(report).get("implementation_allowed"))


def _has_all(text: str, terms: tuple[str, ...]) -> bool:
    return all(term in text for term in terms)


def _has_signed_marker(text: str, marker: str) -> bool:
    pattern = re.compile(rf"^\s*Signed marker:\s*{re.escape(marker)}\s*$", re.MULTILINE)
    return bool(pattern.search(text))


def _p08_ready_for_p17(p08_report: dict[str, Any], p17_sprint_text: str) -> bool:
    summary = _summary(p08_report)
    if _p08_ready(p08_report):
        return True
    return (
        bool(summary.get("ok"))
        and str(summary.get("pilot_ready")) == "conditional_owner_review_required"
        and str(summary.get("enterprise_ready")) == "blocked"
        and _has_signed_marker(p17_sprint_text, "P08_PILOT_READY_OWNER_REVIEW_APPROVED")
    )


def audit_preflight_text(
    p17_sprint_text: str,
    p16_report: dict[str, Any],
    p08_report: dict[str, Any],
    p02_report: dict[str, Any],
    p15_report: dict[str, Any],
    p13_report: dict[str, Any],
    p14_report: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P17Blocker] = []

    if not _implementation_allowed(p16_report):
        blockers.append(
            P17Blocker(
                id="P16_BUILD",
                status=str(_summary(p16_report).get("preflight_status", "unknown")),
                reason="P16 build/runtime scope is not approved as a production-pilot prerequisite",
            )
        )
    if not _p08_ready_for_p17(p08_report, p17_sprint_text):
        blockers.append(
            P17Blocker(
                id="P08_PILOT_READY",
                status=str(_summary(p08_report).get("pilot_ready", "unknown")),
                reason="P08 Global invariant and Pilot-ready gates are not signed for pilot execution",
            )
        )
    if not _p02_ready(p02_report):
        blockers.append(
            P17Blocker(
                id="P02_PRODUCTION_EXPOSURE",
                status=f"stage_b_ready={_summary(p02_report).get('stage_b_ready', 'unknown')}",
                reason="P02 production-exposure/network ACL gate is not approved",
            )
        )
    if not _implementation_allowed(p15_report):
        blockers.append(
            P17Blocker(
                id="P15_CONTRACT_MIGRATION",
                status=str(_summary(p15_report).get("preflight_status", "unknown")),
                reason="P15 contract/migration integration gate has no passing evidence",
            )
        )
    if not (_implementation_allowed(p13_report) and _implementation_allowed(p14_report)):
        blockers.append(
            P17Blocker(
                id="BIAO_MEMBERSHIP_SCOPE_BACKFILL",
                status=(
                    f"p13={_summary(p13_report).get('preflight_status', 'unknown')}; "
                    f"p14={_summary(p14_report).get('preflight_status', 'unknown')}"
                ),
                reason="biao membership/scope/backfill cannot be trusted until registry and migration gates are ready",
            )
        )
    for marker, blocker_id, reason in (
        (
            "BIAO_COHORT_APPROVED_FOR_PILOT",
            "BIAO_COHORT_APPROVAL",
            "biao cohort, owner and observation window are not signed",
        ),
        (
            "P17_PRODUCTION_CHANGE_WINDOW_APPROVED",
            "PRODUCTION_CHANGE_WINDOW",
            "production change window is not approved",
        ),
        (
            "P17_FLAG_MONITORING_ROLLBACK_APPROVED",
            "FLAG_MONITORING_ROLLBACK",
            "flag platform, monitoring, auto-stop and rollback drill are not approved",
        ),
        (
            "P17_DATA_PROTECTION_PRIVACY_APPROVED",
            "DATA_PROTECTION_PRIVACY",
            "privacy/data protection review is not approved",
        ),
    ):
        if not _has_signed_marker(p17_sprint_text, marker):
            blockers.append(P17Blocker(id=blocker_id, status="missing_signed_marker", reason=reason))

    if blockers:
        if "preflight blocked" not in p17_sprint_text:
            errors.append("P17 sprint doc must explicitly record preflight blocked while prerequisites are missing")
        for term in REQUIRED_STOP_LINES:
            if term not in p17_sprint_text:
                errors.append(f"P17 sprint doc missing stop-line constraint: {term}")
        for label, terms in (
            ("cohort", REQUIRED_COHORT_TERMS),
            ("exposure", REQUIRED_EXPOSURE_TERMS),
            ("shadow diff", REQUIRED_SHADOW_TERMS),
            ("RUM/performance", REQUIRED_RUM_TERMS),
            ("automatic stop/rollback", REQUIRED_ROLLBACK_TERMS),
            ("runbook", REQUIRED_RUNBOOK_TERMS),
        ):
            if not _has_all(p17_sprint_text, terms):
                missing = [term for term in terms if term not in p17_sprint_text]
                errors.append(f"P17 sprint doc missing {label} terms: {', '.join(missing)}")
    else:
        warnings.append("P17 prerequisites appear ready; production pilot still requires separate change execution evidence")

    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": "ready_for_pilot_execution" if not blockers else "blocked_missing_pilot_prerequisites",
        "implementation_allowed": not blockers,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p17_sprint_text = _read_required(P17_SPRINT, errors)
    p17_signoff_text = _read_optional(P17_SIGNOFF_PACKET)
    p17_gate_text = p17_sprint_text + "\n" + p17_signoff_text
    p16_report = p16.audit_repo()
    p08_report = p08.audit_repo()
    p02_report = p02.audit_repo(ROOT)
    p15_report = p15.audit_repo()
    p13_report = p13.audit_repo()
    p14_report = p14.audit_repo()
    preflight = audit_preflight_text(
        p17_gate_text,
        p16_report,
        p08_report,
        p02_report,
        p15_report,
        p13_report,
        p14_report,
    )
    errors.extend(preflight["errors"])
    runtime_files = _existing_runtime_files()
    if preflight["preflight_status"] != "ready_for_pilot_execution" and runtime_files:
        errors.append("P17 pilot/runtime files exist while prerequisites are missing: " + ", ".join(runtime_files))
    implementation_status = "not_started"
    proof_files: list[str] = []
    if preflight["preflight_status"] == "ready_for_pilot_execution":
        proof_errors, proof_files = _audit_r0_proof_files()
        errors.extend(proof_errors)
        implementation_status = "core_modules_present" if not proof_errors else "core_modules_incomplete"
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_allowed": preflight["implementation_allowed"],
        "implementation_status": implementation_status,
        "blocker_count": len(preflight["blockers"]),
        "runtime_file_count": len(runtime_files),
        "proof_file_count": len(proof_files),
        "required_proof_file_count": len(P17_R0_REQUIRED_PROOF_FILES),
        "p16_preflight_status": _summary(p16_report).get("preflight_status"),
        "p08_pilot_ready": _summary(p08_report).get("pilot_ready"),
        "p08_enterprise_ready": _summary(p08_report).get("enterprise_ready"),
        "p02_stage_b_ready": _summary(p02_report).get("stage_b_ready"),
        "p02_blocker_count": _summary(p02_report).get("blocker_count"),
        "p15_preflight_status": _summary(p15_report).get("preflight_status"),
        "p13_preflight_status": _summary(p13_report).get("preflight_status"),
        "p14_preflight_status": _summary(p14_report).get("preflight_status"),
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": preflight["warnings"],
        "blockers": preflight["blockers"],
        "runtime_files": runtime_files,
        "proof_files": proof_files,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P17 biao pilot preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless all signed gates allow P17 pilot execution to start",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P17 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P17 pilot execution is not approved because production prerequisites are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
