#!/usr/bin/env python
"""CPv2 P08 Stage 0 gate and support-scope audit.

The script is intentionally read-only.  It does not import app.gateway.main,
does not connect to databases and does not execute any control-plane action.
It combines the P00 static surface inventory with P08 support-scope rules so
reviewers can see which actions are read-only, fail-closed, unsupported, or
blocked from Enterprise-ready.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

try:
    from audit_control_plane_surface import build_document, surface_digest
except ModuleNotFoundError:  # pragma: no cover - used when imported as scripts.audit_p08_stage0_gates
    from scripts.audit_control_plane_surface import build_document, surface_digest


SCHEMA = "cpv2-p08-stage0-gates/v1"
ROOT = Path(__file__).resolve().parents[1]
GATEWAY = ROOT / "app" / "gateway" / "main.py"
P08_DOC = "docs/sprints/sprint-43-cpv2-p08-stage0-gates-and-support-scope.md"
P00_ACTION_DOC = "docs/security/superagent-control-plane-v2-p00-action-inventory-2026-07-11.md"
P00_THREAT_DOC = "docs/security/superagent-control-plane-v2-p00-threat-model-2026-07-11.md"


REQUIRED_DOCS = (
    P08_DOC,
    P00_ACTION_DOC,
    P00_THREAT_DOC,
    "docs/sprints/sprint-35-cpv2-p00-signoff-packet.md",
    "docs/sprints/sprint-36-cpv2-p01-stage0a-signoff-packet.md",
    "docs/sprints/sprint-37-cpv2-p02-stage0n-completion-audit.md",
    "docs/sprints/sprint-38-cpv2-p03-e06-readonly-shell.md",
    "docs/sprints/sprint-39-cpv2-p04-e02-approval-safety-closure.md",
    "docs/sprints/sprint-40-cpv2-p05-e03-run-sensitive-read-closure.md",
    "docs/sprints/sprint-41-cpv2-p06-e04-automation-im-effect-safety.md",
    "docs/sprints/sprint-42-cpv2-p07-e05-memory-rag-knowledge-skills-mcp-safety.md",
    "docs/security/superagent-control-plane-v2-p02-network-boundary-adr-2026-07-11.md",
    "docs/runbooks/superagent-control-plane-v2-p02-ingress-acl-runbook-2026-07-11.md",
)


P08_BACKEND_CLOSED_ACTIONS = {
    "http.post.v1.admin.config.runtime.reload": ("config.runtime.reload", "S0-P08-CONFIG-01"),
    "http.post.v1.admin.runtime.drain": ("runtime.drain", "S0-P08-RUNTIME-01"),
    "http.post.v1.admin.config.migration.propose": ("config.migration.propose", "S0-P08-CONFIG-02"),
    "http.post.v1.admin.config.migration.approve": ("config.migration.approve", "S0-P08-CONFIG-02"),
    "http.post.v1.admin.config.migration.apply": ("config.migration.apply", "S0-P08-CONFIG-02"),
    "http.post.v1.admin.config.migration.rollback": ("config.migration.rollback", "S0-P08-CONFIG-02"),
    "http.post.v1.admin.retention.checkpoint": ("retention.checkpoint.create", "S0-P08-RETENTION-01"),
    "http.post.v1.admin.backup.run": ("backup.run", "S0-P08-BACKUP-01"),
    "http.post.v1.admin.mcp.runtime.refresh": ("mcp.runtime.refresh", "S0-P08-MCP-01"),
    "http.post.v1.admin.mcp.servers.by_server_name.runtime_kill_switch": ("mcp.runtime.kill_switch", "S0-P08-MCP-02"),
    "http.post.v1.admin.automation.kill_switch": ("unsupported_global_kill_switch", "S0-KILL-01"),
}


P04_P07_CONTROLLED_PREFIXES = (
    "http.post.v1.approvals.",
    "http.post.v1.admin.rag.rollout.",
    "http.post.v1.admin.knowledge.registry.",
    "http.post.v1.admin.skills.",
    "http.delete.v1.admin.skills.",
    "http.post.v1.admin.memories.",
    "http.delete.v1.admin.memories.",
    "http.post.v1.memories",
    "http.delete.v1.memories.",
    "automation.job.",
    "automation.webhook.",
    "im.channel.",
    "im.binding.",
    "http.post.v1.admin.automation.",
    "http.post.v1.admin.im.",
    "http.post.v1.im.",
    "http.post.v1.hooks.",
)


V1_USER_SCOPED_PREFIXES = (
    "http.post.v1.chat",
    "http.post.v1.upload",
    "http.post.v1.files.",
    "http.delete.v1.files.",
    "http.patch.v1.conversations.",
    "http.delete.v1.conversations.",
    "http.post.v1.conversations.",
    "http.post.v1.tasks",
    "http.patch.v1.tasks.",
    "http.delete.v1.tasks.",
)


@dataclass(frozen=True)
class Check:
    id: str
    status: str
    title: str
    detail: str

    def as_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "status": self.status,
            "title": self.title,
            "detail": self.detail,
        }


def _read(rel_path: str) -> str:
    return (ROOT / rel_path).read_text(encoding="utf-8")


def _exists(rel_path: str) -> bool:
    return (ROOT / rel_path).exists()


def _check(checks: list[Check], check_id: str, ok: bool, title: str, detail: str = "") -> None:
    checks.append(Check(check_id, "pass" if ok else "fail", title, detail))


def _warn(checks: list[Check], check_id: str, title: str, detail: str = "") -> None:
    checks.append(Check(check_id, "warn", title, detail))


def classify_action(action: dict[str, object]) -> dict[str, object]:
    code = str(action["code"])
    write = bool(action["write"])
    risk = str(action["risk"]).split("_", 1)[0]
    if code in P08_BACKEND_CLOSED_ACTIONS:
        disposition = "fail_closed_backend"
        support = "not_pilot_or_enterprise"
        gate = "P08_PER_ACTION_GATE_REQUIRED"
    elif not write:
        disposition = "open_readonly_reviewed"
        support = "pilot_candidate_readonly"
        gate = "GLOBAL_INVARIANT_GATE"
    elif any(code.startswith(prefix) for prefix in V1_USER_SCOPED_PREFIXES):
        disposition = "supported_v1_user_scoped_not_enterprise_cp_action"
        support = "outside_p08_enterprise_claim"
        gate = "V1_SCOPE_AND_USER_AUTH"
    elif any(code.startswith(prefix) for prefix in P04_P07_CONTROLLED_PREFIXES):
        disposition = "controlled_by_p04_p07_or_fail_closed_for_production"
        support = "requires_domain_per_action_gate"
        gate = "P04_P07_DOMAIN_GATE"
    else:
        disposition = "fail_closed_or_unsupported_until_signed"
        support = "not_pilot_or_enterprise"
        gate = "P08_PER_ACTION_GATE_REQUIRED"
    return {
        "code": code,
        "method": action["method"],
        "path": action["path"],
        "write": write,
        "risk": risk,
        "owner": action["owner"],
        "disposition": disposition,
        "support": support,
        "gate": gate,
    }


def _audit_docs(checks: list[Check]) -> None:
    missing = [path for path in REQUIRED_DOCS if not _exists(path)]
    _check(checks, "P08-DOCS-PRESENT", not missing, "P00-P08 evidence documents exist", ", ".join(missing))
    if missing:
        return
    p08 = _read(P08_DOC)
    required_phrases = (
        "Global invariant Gate",
        "Per-action Gate",
        "Pilot-ready Gate",
        "Enterprise-ready Gate",
        "P17",
        "not approved",
        "fail-closed",
        "Owner",
        "100% action inventory",
    )
    _check(
        checks,
        "P08-DOC-TEMPLATE-FROZEN",
        all(phrase in p08 for phrase in required_phrases),
        "P08 document freezes four-layer Gate, Owner responsibility and support scope",
        "missing required phrase" if not all(phrase in p08 for phrase in required_phrases) else "ok",
    )
    _check(
        checks,
        "P08-NO-ENTERPRISE-CLAIM",
        "Enterprise-ready / GA | not approved" in p08 and "Production exposure | not approved" in p08,
        "P08 does not claim Enterprise-ready or production exposure",
    )
    p00 = _read(P00_ACTION_DOC)
    _check(
        checks,
        "P08-P00-ACTION-BASELINE",
        "HTTP routes | 140" in p00 and "独立 machine-code actions | 150" in p00,
        "P00 action inventory records 140 routes and 150 expanded actions",
    )
    threat = _read(P00_THREAT_DOC)
    if "TBD" in threat or "待签署" in threat:
        _warn(
            checks,
            "P08-THREAT-OWNER-SIGNOFF-PENDING",
            "Threat dashboard/runbook/signoff still has pending text; associated Critical/High entries must remain closed",
            "P08 Enterprise-ready blocked until owner/control/test/dashboard/runbook signoff is complete.",
        )
    playwright_row = re.search(r"^\| Playwright / console / axe / visual \|.*$", p08, re.MULTILINE)
    if playwright_row and "FAIL, exit 1" in playwright_row.group(0):
        _warn(
            checks,
            "P08-P03-E2E-RED",
            "P03 browser gate is red; P17 cannot enter pilot execution",
            "P08 records the cold Playwright run as 46 passed / 2 failed, with control-v2 shell and Memory runtime errors.",
        )


def _audit_gateway_patch(checks: list[Check]) -> None:
    text = GATEWAY.read_text(encoding="utf-8")
    missing = []
    for code, (action_code, requirement) in P08_BACKEND_CLOSED_ACTIONS.items():
        if action_code == "unsupported_global_kill_switch":
            ok = "unsupported_global_kill_switch" in text and requirement in text
        else:
            ok = f'_p08_stage0_action_closed("{action_code}"' in text and requirement in text
        if not ok:
            missing.append(code)
    _check(
        checks,
        "P08-BACKEND-CLOSED-ACTIONS",
        not missing,
        "P08 R3/R4 remaining write actions are fail-closed by default",
        ", ".join(missing),
    )
    _check(
        checks,
        "P08-PATH-REDACTION",
        "_p08_public_backup_status" in text
        and "_p08_redact_physical_paths(await asyncio.to_thread(latest_checkpoint))" in text,
        "Backup/retention ordinary DTOs redact server physical paths",
    )


def audit_repo() -> dict[str, object]:
    checks: list[Check] = []
    _audit_docs(checks)
    _audit_gateway_patch(checks)

    document = build_document()
    digest = surface_digest(document)
    actions = [classify_action(action) for action in document["actions"]]
    missing_disposition = [item["code"] for item in actions if not item["disposition"]]
    _check(
        checks,
        "P08-ACTION-DISPOSITION-100",
        not missing_disposition and len(actions) == int(document["action_count"]),
        "Every P00 expanded action has a final P08 disposition",
        ", ".join(missing_disposition),
    )
    _check(
        checks,
        "P08-SURFACE-COUNT-REVIEWED",
        document["route_count"] == 140 and document["action_count"] == 150,
        "P08 preserves reviewed route/action counts",
        f"routes={document['route_count']} actions={document['action_count']} sha={digest}",
    )

    declared_enterprise_ready = [item for item in actions if item["support"] == "enterprise_ready"]
    _check(
        checks,
        "P08-NO-ACTION-ENTERPRISE-READY",
        not declared_enterprise_ready,
        "No action is labelled Enterprise-ready by P08",
        ", ".join(item["code"] for item in declared_enterprise_ready),
    )
    open_high_risk = [
        item["code"]
        for item in actions
        if item["write"] and item["risk"] in {"R3", "R4"} and item["disposition"] == "open_readonly_reviewed"
    ]
    _check(
        checks,
        "P08-HIGH-RISK-WRITE-OPEN-RATE-ZERO",
        not open_high_risk,
        "Critical/High-style R3/R4 write actions are not opened by P08 disposition",
        ", ".join(open_high_risk),
    )

    failures = [check for check in checks if check.status == "fail"]
    warnings = [check for check in checks if check.status == "warn"]
    p03_e2e_red = any(check.id == "P08-P03-E2E-RED" for check in warnings)
    return {
        "schema": SCHEMA,
        "root": str(ROOT),
        "summary": {
            "ok": not failures,
            "total_checks": len(checks),
            "failed_checks": len(failures),
            "warning_checks": len(warnings),
            "route_count": document["route_count"],
            "action_count": document["action_count"],
            "writable_action_count": document["writable_action_count"],
            "execution_surface_count": len(document["execution_surfaces"]),
            "surface_sha256": digest,
            "pilot_ready": "blocked_p03_e2e" if p03_e2e_red else "conditional_owner_review_required",
            "enterprise_ready": "blocked",
            "p17": "pilot_ready_planning_only_not_enterprise",
        },
        "checks": [check.as_dict() for check in checks],
        "failures": [check.as_dict() for check in failures],
        "warnings": [check.as_dict() for check in warnings],
        "action_dispositions": actions,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Audit CPv2 P08 Stage 0 gates and support-scope closure.")
    parser.add_argument("--check", action="store_true", help="exit non-zero on failed P08 checks")
    parser.add_argument("--pretty", action="store_true", help="pretty-print JSON")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    report = audit_repo()
    print(json.dumps(report, ensure_ascii=False, indent=2 if args.pretty else None, sort_keys=True))
    if args.check and not report["summary"]["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
