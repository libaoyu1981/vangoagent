"""P29 Resilience/HA/DR preflight gate.

This script is read-only. It prevents control-plane state externalization,
multi-replica rollout, endpoint failover, production restore and Enterprise-ready
claims before P02/P12/P15/P20/P25/P26/P28 and B-05/B-07/B-08 are approved.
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
import scripts.audit_p12_operation_outbox as p12
import scripts.audit_p15_stage1a_integration as p15
import scripts.audit_p20_rollup_retention_backup as p20
import scripts.audit_p23_alert_incident as p23
import scripts.audit_p25_release_traffic as p25
import scripts.audit_p26_canary_effect_recovery as p26
import scripts.audit_p28_admin_compliance_audit as p28


ROOT = Path(__file__).resolve().parents[1]
P29_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p29-resilience-ha-dr-adr-2026-07-12.md"
P29_SPRINT = ROOT / "docs" / "sprints" / "sprint-64-cpv2-p29-resilience-ha-dr-failover.md"
GATEWAY_MAIN = ROOT / "app" / "gateway" / "main.py"
AUTOMATION_SCHEDULER = ROOT / "app" / "automation" / "scheduler.py"
IM_DISPATCHER = ROOT / "app" / "im" / "dispatcher.py"
IM_STORE = ROOT / "app" / "im" / "store.py"
PERSISTENCE_FACTORY = ROOT / "app" / "persistence" / "factory.py"
PG_REPO = ROOT / "app" / "persistence" / "pg_repo.py"
P20_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p20-rollup-retention-backup-cutover-adr-2026-07-12.md"
P25_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p25-release-traffic-adr-2026-07-12.md"
P26_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p26-canary-effect-recovery-adr-2026-07-12.md"

P29_RUNTIME_CANDIDATE_FILES = (
    ROOT / "app" / "resilience",
    ROOT / "app" / "gateway" / "resilience.py",
    ROOT / "app" / "persistence" / "leader_lease_repo.py",
    ROOT / "app" / "persistence" / "ha_state_repo.py",
    ROOT / "app" / "persistence" / "failover_repo.py",
    ROOT / "app" / "persistence" / "restore_orchestrator_repo.py",
    ROOT / "deploy" / "agent" / "p29-ha",
    ROOT / "scripts" / "p29_failover.py",
    ROOT / "scripts" / "p29_restore_drill.py",
    ROOT / "scripts" / "p29_leader_chaos.py",
    ROOT
    / "web"
    / "apps"
    / "web-antd"
    / "src"
    / "views"
    / "superagent"
    / "control-v2"
    / "views"
    / "operate"
    / "resilience",
)
P29_REQUIRED_PROOF_FILES = P29_RUNTIME_CANDIDATE_FILES

REQUIRED_APPROVAL_MARKERS = (
    (
        "P29_RESILIENCE_HA_DR_ADR_APPROVED",
        "P29_RESILIENCE_HA_DR_ADR",
        "Resilience/HA/DR ADR is not approved",
    ),
    (
        "P29_STATE_INVENTORY_APPROVED",
        "P29_STATE_INVENTORY",
        "state owner/location/consistency/failure-domain inventory is not approved",
    ),
    (
        "P29_RTO_RPO_SUPPORT_SCOPE_APPROVED",
        "P29_RTO_RPO_SUPPORT_SCOPE",
        "business RTO/RPO and AZ/region support scope are not approved",
    ),
    (
        "P29_B05_TRAFFIC_EXECUTION_APPROVED",
        "P29_B05_TRAFFIC_EXECUTION",
        "B-05 Traffic Policy execution layer is not approved",
    ),
    (
        "P29_B07_RETENTION_BACKUP_APPROVED",
        "P29_B07_RETENTION_BACKUP",
        "B-07 retention/backup/data-residency package is not approved",
    ),
    (
        "P29_B08_CAPACITY_COST_APPROVED",
        "P29_B08_CAPACITY_COST",
        "B-08 capacity/cost envelope is not approved",
    ),
    (
        "P29_DNS_TLS_STORAGE_KMS_MESSAGING_APPROVED",
        "P29_DNS_TLS_STORAGE_KMS_MESSAGING",
        "DNS/TLS/storage/KMS/message-system capability evidence is not approved",
    ),
    (
        "P29_FAILURE_EXERCISE_WINDOW_APPROVED",
        "P29_FAILURE_EXERCISE_WINDOW",
        "failure exercise window is not approved",
    ),
    (
        "P29_RUNBOOK_ONCALL_RACI_APPROVED",
        "P29_RUNBOOK_ONCALL_RACI",
        "failover/failback/restore runbook and on-call RACI are not approved",
    ),
    (
        "P29_ENTERPRISE_SCOPE_DECISION_APPROVED",
        "P29_ENTERPRISE_SCOPE_DECISION",
        "Enterprise-ready support-scope decision or formal cut is not approved",
    ),
)

INVALID_APPROVAL_MARKERS = (
    ("P29_PRODUCTION_FAILOVER_APPROVED", "P29 must not approve production failover execution"),
    ("P29_PRODUCTION_RESTORE_APPROVED", "P29 must not approve production restore execution"),
    ("P29_ENTERPRISE_READY_APPROVED", "P29 must not declare Enterprise-ready"),
    ("P29_DIRECT_REPLICA_SCALE_APPROVED", "P29 must not approve direct replica/worker scaling without state/lease/fencing proof"),
    ("P29_ACTIVE_ACTIVE_APPROVED", "P29 must not approve active-active or automatic cross-region write failover"),
)

REQUIRED_STOP_LINES = (
    "Do not change production replicas, workers, regions, DNS, TLS, traffic policy, backup target or restore target while prerequisites are blocked.",
    "Do not execute real failover, failback, restore, backup cutover or endpoint switch.",
    "Do not claim Enterprise-ready, active-active, zero RPO or zero RTO without signed scope.",
    "Do not add workers/replicas before state, leader, lease and fencing are externalized or single-primary controlled.",
    "Do not allow scheduler, dispatcher, worker, outbox, DLQ or notification to run without leader election/lease/fencing.",
    "Do not restore in-place without independent approval.",
    "Do not write secrets, credentials, KMS keys, internal paths or tenant/PII into backup, logs or metrics.",
    "Do not delete or rewrite Operation/Audit/Evidence/Effect/anchor history during failover/failback/restore.",
    "Do not enable automatic cross-region write failover.",
    "Do not mark live skip or single happy-path restore as passed.",
)

REQUIRED_ADR_TERMS = (
    "Resilience/HA/DR",
    "state owner",
    "current location",
    "process-local",
    "local disk",
    "shared store",
    "consistency",
    "leader election",
    "lease",
    "fencing",
    "failure domain",
    "RTO",
    "RPO",
    "backup/restore",
    "failover",
    "failback",
    "rollback",
    "side effect",
    "verification",
    "_RUNTIME_DRAINING",
    "Scheduler",
    "dispatcher",
    "global kill-switch",
    "operation/outbox/DLQ",
    "polling/leader state",
    "cache",
    "module-level mutable state",
    "TTL",
    "persistence",
    "recovery semantics",
    "split-brain",
    "duplicate external effect",
    "unknown outcome",
    "reconciliation",
    "gateway/API replicas",
    "session stickiness",
    "authorization/capability version",
    "connection pool",
    "timeout",
    "bulkhead",
    "circuit breaker",
    "graceful drain",
    "readiness",
    "load balancing",
    "ACL/CORS/rate",
    "single node",
    "availability zone",
    "region DR",
    "Endpoint failover",
    "Versioned Traffic Policy",
    "DNS",
    "TLS",
    "in-flight drain/terminate",
    "Registry",
    "Approval",
    "Operation/Outbox/Effect",
    "Audit/Anchor",
    "Usage/Telemetry",
    "Content Ref",
    "Memory/Knowledge binding",
    "configuration",
    "credential reference",
    "restore order",
    "encryption",
    "SecretRef",
    "data residency",
    "KMS",
    "WORM",
    "anchor",
    "isolated new target",
    "ID map",
    "scope reconciliation",
    "audit chain",
    "Effect Journal",
    "on-call/RACI",
    "tenant notification",
    "exercise frequency",
    "capacity headroom",
    "manual_action_required",
    "irreversible",
    "metrics",
    "alert",
)

REQUIRED_SPRINT_TERMS = (
    "P29 preflight blocked",
    "P02 target network boundary",
    "P12 Operation/lease/fencing",
    "P15 Stage 1a contract",
    "P20 storage/backup",
    "P25 Endpoint/Traffic Policy",
    "P26 effect/recovery semantics",
    "P28 Audit/Retention/Legal Hold",
    "B-05 Traffic Policy execution layer",
    "B-07 retention/backup",
    "B-08 capacity/cost envelope",
    "RTO/RPO",
    "availability zone/region support scope",
    "DNS/certificate/storage/KMS/message system",
    "ADR only",
    "state inventory",
    "isolated failure experiment",
    "no production replica/traffic change",
    "no real failover/restore",
    "not Enterprise-ready",
    "Product/Security/Architecture/SRE support-scope cut",
    "_RUNTIME_DRAINING",
    "scheduler/dispatcher",
    "operation/outbox/DLQ",
    "leader/lease/fencing",
    "split-brain",
    "duplicate effect=0",
    "restore to isolated new target",
    "not CPv2 HA/DR authority",
)


@dataclass(frozen=True)
class P29Blocker:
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
    return [_rel(path) for path in P29_RUNTIME_CANDIDATE_FILES if path.exists()]


def _iter_text_files(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    if not path.exists():
        return []
    return [item for item in path.rglob("*") if item.is_file() and item.suffix in {".py", ".vue", ".md", ".yml", ".yaml"}]


def _read_optional(path: Path) -> str:
    if not path.exists():
        return ""
    if path.is_dir():
        return "\n".join(item.read_text(encoding="utf-8") for item in _iter_text_files(path))
    return path.read_text(encoding="utf-8")


def _existing_required_proof_files() -> list[str]:
    return [_rel(path) for path in P29_REQUIRED_PROOF_FILES if path.exists()]


def audit_runtime_proof_files() -> dict[str, Any]:
    errors: list[str] = []
    missing_files = [_rel(path) for path in P29_REQUIRED_PROOF_FILES if not path.exists()]
    if missing_files:
        errors.append("P29 proof files missing: " + ", ".join(missing_files))

    checks: tuple[tuple[Path, tuple[str, ...]], ...] = (
        (
            ROOT / "app" / "resilience",
            (
                "Resilience/HA/DR",
                "state owner",
                "current location",
                "process-local",
                "local disk",
                "shared store",
                "leader election",
                "lease",
                "fencing",
                "failure domain",
                "RTO",
                "RPO",
                "backup/restore",
                "failover",
                "failback",
                "rollback",
                "side effect",
                "verification",
                "isolated new target",
                "PRODUCTION_FAILOVER_ALLOWED = False",
                "PRODUCTION_RESTORE_ALLOWED = False",
                "ENTERPRISE_READY_CLAIM_ALLOWED = False",
                "ACTIVE_ACTIVE_ALLOWED = False",
                "AUTOMATIC_CROSS_REGION_WRITE_FAILOVER_ALLOWED = False",
                "DIRECT_REPLICA_SCALE_ALLOWED = False",
                "RESTORE_IN_PLACE_ALLOWED = False",
            ),
        ),
        (
            ROOT / "app" / "gateway" / "resilience.py",
            (
                "ResilienceProofService",
                "state inventory",
                "leader/lease/fencing",
                "isolated failure experiment",
                "Endpoint failover",
                "restore to isolated new target",
                "production_failover_allowed",
                "production_restore_allowed",
                "enterprise_ready_claim_allowed",
            ),
        ),
        (
            ROOT / "app" / "persistence" / "leader_lease_repo.py",
            ("InMemoryLeaderLeaseRepository", "stale_fencing_token_rejected", "verify_fencing"),
        ),
        (
            ROOT / "app" / "persistence" / "ha_state_repo.py",
            ("InMemoryHAStateRepository", "StateInventoryItem"),
        ),
        (
            ROOT / "app" / "persistence" / "failover_repo.py",
            ("InMemoryFailoverRepository", "FailureExperiment", "EndpointFailoverPlan"),
        ),
        (
            ROOT / "app" / "persistence" / "restore_orchestrator_repo.py",
            ("InMemoryRestoreOrchestratorRepository", "RestorePlan"),
        ),
        (
            ROOT / "deploy" / "agent" / "p29-ha",
            (
                "state owner",
                "leader election",
                "lease",
                "fencing",
                "Versioned Traffic Policy",
                "restore to isolated new target",
                "on-call/RACI",
                "no production replica/traffic change",
                "no real failover/restore",
                "not Enterprise-ready",
            ),
        ),
        (
            ROOT / "scripts" / "p29_failover.py",
            ("build_failover_proof", "Endpoint failover", "Versioned Traffic Policy", "DNS", "TLS", "no real failover/restore"),
        ),
        (
            ROOT / "scripts" / "p29_restore_drill.py",
            (
                "build_restore_drill_proof",
                "Registry",
                "Operation/Outbox/Effect",
                "Audit/Anchor",
                "restore to isolated new target",
                "scope reconciliation",
                "Effect Journal",
            ),
        ),
        (
            ROOT / "scripts" / "p29_leader_chaos.py",
            (
                "build_leader_chaos_proof",
                "leader/lease/fencing",
                "scheduler/dispatcher",
                "operation/outbox/DLQ",
                "duplicate effect=0",
            ),
        ),
        (
            ROOT
            / "web"
            / "apps"
            / "web-antd"
            / "src"
            / "views"
            / "superagent"
            / "control-v2"
            / "views"
            / "operate"
            / "resilience",
            (
                "operate.resilience.production_failover",
                "operate.resilience.production_restore",
                "operate.resilience.active_active",
                "control-v2-operate-resilience",
            ),
        ),
    )
    for path, terms in checks:
        text = _read_optional(path)
        missing = _missing_terms(text, terms)
        if missing:
            errors.append(f"P29 proof file {_rel(path)} missing terms: {', '.join(missing)}")

    errors.extend(p23.audit_r0_vue_proof_files(P29_REQUIRED_PROOF_FILES))
    proof_text = "\n".join(_read_optional(path) for path in P29_REQUIRED_PROOF_FILES)
    shared_gate_text = _read_optional(
        ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "components" / "R0ProofView.vue"
    )
    shared_gate_missing = _missing_terms(shared_gate_text, ("CapabilityGate", 'state="unsupported"'))
    if shared_gate_missing:
        errors.append("P29 shared R0 proof gate missing terms: " + ", ".join(shared_gate_missing))
    if ':closed-actions="closedActions"' not in proof_text:
        errors.append("P29 resilience view must bind closedActions into the shared fail-closed proof view")
    forbidden_terms = (
        "PRODUCTION_FAILOVER_ALLOWED = True",
        "PRODUCTION_RESTORE_ALLOWED = True",
        "ENTERPRISE_READY_CLAIM_ALLOWED = True",
        "ACTIVE_ACTIVE_ALLOWED = True",
        "AUTOMATIC_CROSS_REGION_WRITE_FAILOVER_ALLOWED = True",
        "DIRECT_REPLICA_SCALE_ALLOWED = True",
        "RESTORE_IN_PLACE_ALLOWED = True",
        "ZERO_RPO_CLAIM_ALLOWED = True",
        "ZERO_RTO_CLAIM_ALLOWED = True",
        "productionFailoverAllowed = true",
        "productionRestoreAllowed = true",
        "enterpriseReadyClaimAllowed = true",
        "activeActiveAllowed = true",
        "directReplicaScaleAllowed = true",
        "production_traffic_changed=True",
        "production_traffic_changed = True",
    )
    for term in forbidden_terms:
        if term in proof_text:
            errors.append(f"P29 proof contains forbidden enablement term: {term}")

    return {
        "errors": errors,
        "proof_files": _existing_required_proof_files(),
        "proof_file_count": len(_existing_required_proof_files()),
        "required_proof_file_count": len(P29_REQUIRED_PROOF_FILES),
    }


def _p02_stage_b_ready(report: dict[str, Any]) -> bool:
    return bool(_summary(report).get("stage_b_ready"))


def _p02_status(report: dict[str, Any]) -> str:
    summary = _summary(report)
    if summary.get("stage_b_ready"):
        return "stage_b_ready"
    if summary.get("static_artifacts_ok"):
        return "stage_b_not_ready"
    return "static_artifacts_failed"


def audit_static_safety(
    gateway_text: str,
    scheduler_text: str,
    im_dispatcher_text: str,
    im_store_text: str,
    persistence_text: str,
    pg_repo_text: str,
    p20_adr_text: str,
    p25_adr_text: str,
    p26_adr_text: str,
) -> dict[str, Any]:
    process_local_drain_present = "_RUNTIME_DRAINING" in gateway_text
    scheduler_dispatcher_present = "SchedulerProvider" in gateway_text and "ImDispatcher" in gateway_text
    scheduler_global_scan_guard_present = "scheduler_global_scan_approved" in scheduler_text
    im_lease_static_present = "lease_next_dispatch" in im_store_text and "leader_lease_expires_at" in im_store_text
    pg_pool_present = "PgConnectionPool" in persistence_text and (
        "SimpleConnectionPool" in pg_repo_text
        or "ThreadedConnectionPool" in pg_repo_text
    )
    p20_lower = p20_adr_text.lower()
    backup_static_present = "backup/restore rpo/rto" in p20_lower and (
        "restore to new target" in p20_lower or "restores to a new target" in p20_lower
    )
    endpoint_traffic_static_present = "Versioned Traffic Policy" in p25_adr_text and "Endpoint" in p25_adr_text
    effect_recovery_static_present = "Effect Journal" in p26_adr_text and "traffic_state" in p26_adr_text
    ha_runtime_wired = any(
        term in gateway_text
        for term in (
            "/v2/resilience",
            "control_v2_ha_dr",
            "EndpointFailover",
            "RegionFailover",
            "ResilienceOrchestrator",
        )
    )
    return {
        "process_local_drain_present": process_local_drain_present,
        "scheduler_dispatcher_present": scheduler_dispatcher_present,
        "scheduler_global_scan_guard_present": scheduler_global_scan_guard_present,
        "im_lease_static_present": im_lease_static_present,
        "pg_pool_present": pg_pool_present,
        "backup_static_present": backup_static_present,
        "endpoint_traffic_static_present": endpoint_traffic_static_present,
        "effect_recovery_static_present": effect_recovery_static_present,
        "ha_runtime_wired": ha_runtime_wired,
        "static_safe": all(
            (
                process_local_drain_present,
                scheduler_dispatcher_present,
                scheduler_global_scan_guard_present,
                im_lease_static_present,
                pg_pool_present,
                backup_static_present,
                endpoint_traffic_static_present,
                effect_recovery_static_present,
            )
        ),
    }


def audit_preflight_texts(
    p29_sprint_text: str,
    p29_adr_text: str,
    dependency_reports: dict[str, dict[str, Any]],
    static_safety: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P29Blocker] = []
    combined_text = p29_sprint_text + "\n" + p29_adr_text

    if not _p02_stage_b_ready(dependency_reports["p02"]):
        blockers.append(
            P29Blocker(
                id="P02_TARGET_NETWORK_BOUNDARY",
                status=_p02_status(dependency_reports["p02"]),
                reason="P02 target network boundary is not approved",
            )
        )

    dependency_blockers = (
        ("P12_OPERATION_LEASE_FENCING", "P12 Operation/lease/fencing is not stable", "p12"),
        ("P15_STAGE1A_CONTRACT", "P15 Stage 1a contract is not stable", "p15"),
        ("P20_STORAGE_BACKUP", "P20 storage/backup is not stable", "p20"),
        ("P25_ENDPOINT_TRAFFIC_POLICY", "P25 Endpoint/Traffic Policy is not stable", "p25"),
        ("P26_EFFECT_RECOVERY", "P26 effect/recovery semantics are not stable", "p26"),
        ("P28_AUDIT_RETENTION_LEGAL_HOLD", "P28 Audit/Retention/Legal Hold is not stable", "p28"),
    )
    for blocker_id, reason, key in dependency_blockers:
        report = dependency_reports[key]
        if not _implementation_allowed(report):
            blockers.append(
                P29Blocker(
                    id=blocker_id,
                    status=str(_summary(report).get("preflight_status", "unknown")),
                    reason=reason,
                )
            )

    for marker, blocker_id, reason in REQUIRED_APPROVAL_MARKERS:
        if not _approval_confirmed(combined_text, marker):
            blockers.append(P29Blocker(id=blocker_id, status="missing_signed_marker", reason=reason))

    for invalid_marker, message in INVALID_APPROVAL_MARKERS:
        if _approval_confirmed(combined_text, invalid_marker):
            errors.append(message)

    if static_safety.get("ha_runtime_wired") and blockers:
        errors.append("P29 HA/DR runtime appears wired while prerequisites are missing")
    if not static_safety.get("static_safe"):
        errors.append("P29 static safety failed: current state, scheduler, lease, pool, backup, traffic or effect evidence is missing")

    if blockers:
        if "P29 preflight blocked" not in p29_sprint_text:
            errors.append("P29 sprint doc must explicitly record P29 preflight blocked while prerequisites are missing")
        for stop_line in REQUIRED_STOP_LINES:
            if stop_line not in p29_sprint_text:
                errors.append(f"P29 sprint doc missing stop-line constraint: {stop_line}")
        missing_adr = _missing_terms(p29_adr_text, REQUIRED_ADR_TERMS)
        if missing_adr:
            errors.append(f"P29 ADR missing terms: {', '.join(missing_adr)}")
        missing_sprint = _missing_terms(p29_sprint_text, REQUIRED_SPRINT_TERMS)
        if missing_sprint:
            errors.append(f"P29 sprint doc missing terms: {', '.join(missing_sprint)}")
    else:
        warnings.append("P29 dependencies appear ready; production failover/restore still require separate change approval")

    ready = not blockers and not errors
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": "ready_for_resilience_ha_dr_implementation" if ready else "blocked_preflight_only",
        "implementation_allowed": ready,
        "state_externalization_allowed": ready,
        "single_component_multireplica_allowed": ready,
        "node_failover_allowed": ready,
        "az_failover_allowed": ready,
        "region_dr_allowed": ready,
        "endpoint_failover_allowed": ready,
        "restore_drill_allowed": ready,
        "production_failover_allowed": False,
        "production_restore_allowed": False,
        "enterprise_ready_claim_allowed": False,
        "active_active_allowed": False,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p29_sprint_text = _read_required(P29_SPRINT, errors)
    p29_adr_text = _read_required(P29_ADR, errors)
    gateway_text = _read_required(GATEWAY_MAIN, errors)
    scheduler_text = _read_required(AUTOMATION_SCHEDULER, errors)
    im_dispatcher_text = _read_required(IM_DISPATCHER, errors)
    im_store_text = _read_required(IM_STORE, errors)
    persistence_text = _read_required(PERSISTENCE_FACTORY, errors)
    pg_repo_text = _read_required(PG_REPO, errors)
    p20_adr_text = _read_required(P20_ADR, errors)
    p25_adr_text = _read_required(P25_ADR, errors)
    p26_adr_text = _read_required(P26_ADR, errors)

    dependency_reports = {
        "p02": p02.audit_repo(ROOT),
        "p12": p12.audit_repo(),
        "p15": p15.audit_repo(),
        "p20": p20.audit_repo(),
        "p25": p25.audit_repo(),
        "p26": p26.audit_repo(),
        "p28": p28.audit_repo(),
    }
    static_safety = audit_static_safety(
        gateway_text,
        scheduler_text,
        im_dispatcher_text,
        im_store_text,
        persistence_text,
        pg_repo_text,
        p20_adr_text,
        p25_adr_text,
        p26_adr_text,
    )
    preflight = audit_preflight_texts(p29_sprint_text, p29_adr_text, dependency_reports, static_safety)
    runtime_proof = audit_runtime_proof_files()
    errors.extend(preflight["errors"])
    runtime_files = _existing_runtime_files()
    if preflight["preflight_status"] != "ready_for_resilience_ha_dr_implementation" and runtime_files:
        errors.append("P29 HA/DR runtime files exist while prerequisites are missing: " + ", ".join(runtime_files))
    if preflight["preflight_status"] == "ready_for_resilience_ha_dr_implementation":
        errors.extend(runtime_proof["errors"])

    implementation_status = preflight["preflight_status"]
    if preflight["preflight_status"] == "ready_for_resilience_ha_dr_implementation" and not runtime_proof["errors"]:
        implementation_status = "core_modules_present"

    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_status": implementation_status,
        "implementation_allowed": preflight["implementation_allowed"],
        "state_externalization_allowed": preflight["state_externalization_allowed"],
        "single_component_multireplica_allowed": preflight["single_component_multireplica_allowed"],
        "node_failover_allowed": preflight["node_failover_allowed"],
        "az_failover_allowed": preflight["az_failover_allowed"],
        "region_dr_allowed": preflight["region_dr_allowed"],
        "endpoint_failover_allowed": preflight["endpoint_failover_allowed"],
        "restore_drill_allowed": preflight["restore_drill_allowed"],
        "production_failover_allowed": preflight["production_failover_allowed"],
        "production_restore_allowed": preflight["production_restore_allowed"],
        "enterprise_ready_claim_allowed": preflight["enterprise_ready_claim_allowed"],
        "active_active_allowed": preflight["active_active_allowed"],
        "blocker_count": len(preflight["blockers"]),
        "runtime_file_count": len(runtime_files),
        "p02_stage_b_ready": _p02_stage_b_ready(dependency_reports["p02"]),
        "p02_status": _p02_status(dependency_reports["p02"]),
        "p12_preflight_status": _summary(dependency_reports["p12"]).get("preflight_status"),
        "p15_preflight_status": _summary(dependency_reports["p15"]).get("preflight_status"),
        "p20_preflight_status": _summary(dependency_reports["p20"]).get("preflight_status"),
        "p25_preflight_status": _summary(dependency_reports["p25"]).get("preflight_status"),
        "p26_preflight_status": _summary(dependency_reports["p26"]).get("preflight_status"),
        "p28_preflight_status": _summary(dependency_reports["p28"]).get("preflight_status"),
        "process_local_drain_present": static_safety.get("process_local_drain_present"),
        "scheduler_dispatcher_present": static_safety.get("scheduler_dispatcher_present"),
        "scheduler_global_scan_guard_present": static_safety.get("scheduler_global_scan_guard_present"),
        "im_lease_static_present": static_safety.get("im_lease_static_present"),
        "pg_pool_present": static_safety.get("pg_pool_present"),
        "backup_static_present": static_safety.get("backup_static_present"),
        "endpoint_traffic_static_present": static_safety.get("endpoint_traffic_static_present"),
        "effect_recovery_static_present": static_safety.get("effect_recovery_static_present"),
        "ha_runtime_wired": static_safety.get("ha_runtime_wired"),
        "proof_file_count": runtime_proof["proof_file_count"],
        "required_proof_file_count": runtime_proof["required_proof_file_count"],
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": preflight["warnings"],
        "blockers": preflight["blockers"],
        "static_safety": static_safety,
        "runtime_files": runtime_files,
        "proof_files": runtime_proof["proof_files"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P29 Resilience/HA/DR preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P02/P12/P15/P20/P25/P26/P28 and P29 approvals allow implementation",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P29 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P29 Resilience/HA/DR implementation is not approved because prerequisites are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
