from __future__ import annotations

import scripts.audit_p29_resilience_ha_dr as p29


def _ready_report(status: str = "ready_for_implementation") -> dict[str, object]:
    return {"summary": {"implementation_allowed": True, "preflight_status": status, "ok": True}}


def _blocked_report(status: str) -> dict[str, object]:
    return {"summary": {"implementation_allowed": False, "preflight_status": status, "ok": True}}


def _dependency_reports(ready: bool = False) -> dict[str, dict[str, object]]:
    if ready:
        return {
            "p02": {"summary": {"stage_b_ready": True, "static_artifacts_ok": True}},
            "p12": _ready_report("p12_ready"),
            "p15": _ready_report("p15_ready"),
            "p20": _ready_report("p20_ready"),
            "p25": _ready_report("p25_ready"),
            "p26": _ready_report("p26_ready"),
            "p28": _ready_report("p28_ready"),
        }
    return {
        "p02": {"summary": {"stage_b_ready": False, "static_artifacts_ok": True}},
        "p12": _blocked_report("blocked_missing_p10_or_b06"),
        "p15": _blocked_report("blocked_missing_stage1a_evidence"),
        "p20": _blocked_report("blocked_preflight_only"),
        "p25": _blocked_report("blocked_preflight_only"),
        "p26": _blocked_report("blocked_preflight_only"),
        "p28": _blocked_report("blocked_preflight_only"),
    }


def _static_safety(ok: bool = True, *, runtime_wired: bool = False) -> dict[str, object]:
    return {
        "process_local_drain_present": ok,
        "scheduler_dispatcher_present": ok,
        "scheduler_global_scan_guard_present": ok,
        "im_lease_static_present": ok,
        "pg_pool_present": ok,
        "backup_static_present": ok,
        "endpoint_traffic_static_present": ok,
        "effect_recovery_static_present": ok,
        "ha_runtime_wired": runtime_wired,
        "static_safe": ok,
    }


def _complete_blocked_text() -> tuple[str, str]:
    sprint = """
P29 preflight blocked
Do not change production replicas, workers, regions, DNS, TLS, traffic policy, backup target or restore target while prerequisites are blocked.
Do not execute real failover, failback, restore, backup cutover or endpoint switch.
Do not claim Enterprise-ready, active-active, zero RPO or zero RTO without signed scope.
Do not add workers/replicas before state, leader, lease and fencing are externalized or single-primary controlled.
Do not allow scheduler, dispatcher, worker, outbox, DLQ or notification to run without leader election/lease/fencing.
Do not restore in-place without independent approval.
Do not write secrets, credentials, KMS keys, internal paths or tenant/PII into backup, logs or metrics.
Do not delete or rewrite Operation/Audit/Evidence/Effect/anchor history during failover/failback/restore.
Do not enable automatic cross-region write failover.
Do not mark live skip or single happy-path restore as passed.
P02 target network boundary
P12 Operation/lease/fencing
P15 Stage 1a contract
P20 storage/backup
P25 Endpoint/Traffic Policy
P26 effect/recovery semantics
P28 Audit/Retention/Legal Hold
B-05 Traffic Policy execution layer
B-07 retention/backup
B-08 capacity/cost envelope
RTO/RPO
availability zone/region support scope
DNS/certificate/storage/KMS/message system
ADR only
state inventory
isolated failure experiment
no production replica/traffic change
no real failover/restore
not Enterprise-ready
Product/Security/Architecture/SRE support-scope cut
_RUNTIME_DRAINING
scheduler/dispatcher
operation/outbox/DLQ
leader/lease/fencing
split-brain
duplicate effect=0
restore to isolated new target
not CPv2 HA/DR authority
"""
    adr = """
Resilience/HA/DR
state owner
current location
process-local
local disk
shared store
consistency
leader election
lease
fencing
failure domain
RTO
RPO
backup/restore
failover
failback
rollback
side effect
verification
_RUNTIME_DRAINING
Scheduler
dispatcher
global kill-switch
operation/outbox/DLQ
polling/leader state
cache
module-level mutable state
TTL
persistence
recovery semantics
split-brain
duplicate external effect
unknown outcome
reconciliation
gateway/API replicas
session stickiness
authorization/capability version
connection pool
timeout
bulkhead
circuit breaker
graceful drain
readiness
load balancing
ACL/CORS/rate
single node
availability zone
region DR
Endpoint failover
Versioned Traffic Policy
DNS
TLS
in-flight drain/terminate
Registry
Approval
Operation/Outbox/Effect
Audit/Anchor
Usage/Telemetry
Content Ref
Memory/Knowledge binding
configuration
credential reference
restore order
encryption
SecretRef
data residency
KMS
WORM
anchor
isolated new target
ID map
scope reconciliation
audit chain
Effect Journal
on-call/RACI
tenant notification
exercise frequency
capacity headroom
manual_action_required
irreversible
metrics
alert
"""
    return sprint, adr


def _approval_markers() -> str:
    return """
APPROVAL_CONFIRMED::P29_RESILIENCE_HA_DR_ADR_APPROVED owner=Architecture/SRE/Security
APPROVAL_CONFIRMED::P29_STATE_INVENTORY_APPROVED owner=Architecture/SRE/Backend
APPROVAL_CONFIRMED::P29_RTO_RPO_SUPPORT_SCOPE_APPROVED owner=Product/SRE/Data
APPROVAL_CONFIRMED::P29_B05_TRAFFIC_EXECUTION_APPROVED owner=Architecture/SRE
APPROVAL_CONFIRMED::P29_B07_RETENTION_BACKUP_APPROVED owner=Compliance/Data/Security
APPROVAL_CONFIRMED::P29_B08_CAPACITY_COST_APPROVED owner=SRE/Data/Finance
APPROVAL_CONFIRMED::P29_DNS_TLS_STORAGE_KMS_MESSAGING_APPROVED owner=SRE/Security
APPROVAL_CONFIRMED::P29_FAILURE_EXERCISE_WINDOW_APPROVED owner=SRE/Product
APPROVAL_CONFIRMED::P29_RUNBOOK_ONCALL_RACI_APPROVED owner=SRE/QA/Product
APPROVAL_CONFIRMED::P29_ENTERPRISE_SCOPE_DECISION_APPROVED owner=Product/Security/Architecture/SRE
"""


def test_p29_preflight_is_ready_and_core_modules_are_present_after_signed_inputs() -> None:
    report = p29.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_resilience_ha_dr_implementation"
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["state_externalization_allowed"] is True
    assert report["summary"]["single_component_multireplica_allowed"] is True
    assert report["summary"]["node_failover_allowed"] is True
    assert report["summary"]["az_failover_allowed"] is True
    assert report["summary"]["region_dr_allowed"] is True
    assert report["summary"]["endpoint_failover_allowed"] is True
    assert report["summary"]["restore_drill_allowed"] is True
    assert report["summary"]["production_failover_allowed"] is False
    assert report["summary"]["production_restore_allowed"] is False
    assert report["summary"]["enterprise_ready_claim_allowed"] is False
    assert report["summary"]["active_active_allowed"] is False
    assert report["summary"]["runtime_file_count"] == len(p29.P29_RUNTIME_CANDIDATE_FILES)
    assert report["summary"]["proof_file_count"] == len(p29.P29_REQUIRED_PROOF_FILES)
    assert report["summary"]["required_proof_file_count"] == len(p29.P29_REQUIRED_PROOF_FILES)
    assert report["summary"]["p02_stage_b_ready"] is True
    assert report["summary"]["p02_status"] == "stage_b_ready"
    assert report["summary"]["p12_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p15_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p20_preflight_status"] == "ready_for_rollup_backup_preparation"
    assert report["summary"]["p25_preflight_status"] == "ready_for_release_traffic_implementation"
    assert report["summary"]["p26_preflight_status"] == "ready_for_canary_effect_recovery_implementation"
    assert report["summary"]["p28_preflight_status"] == "ready_for_admin_compliance_audit_implementation"
    assert report["summary"]["process_local_drain_present"] is True
    assert report["summary"]["scheduler_dispatcher_present"] is True
    assert report["summary"]["scheduler_global_scan_guard_present"] is True
    assert report["summary"]["im_lease_static_present"] is True
    assert report["summary"]["pg_pool_present"] is True
    assert report["summary"]["backup_static_present"] is True
    assert report["summary"]["endpoint_traffic_static_present"] is True
    assert report["summary"]["effect_recovery_static_present"] is True
    assert report["summary"]["ha_runtime_wired"] is False
    assert report["blockers"] == []


def test_p29_text_accepts_ready_dependencies_and_signed_markers_without_production_failover() -> None:
    sprint, adr = _complete_blocked_text()
    markers = _approval_markers()

    result = p29.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _dependency_reports(ready=True),
        _static_safety(),
    )

    assert result["preflight_status"] == "ready_for_resilience_ha_dr_implementation"
    assert result["implementation_allowed"] is True
    assert result["state_externalization_allowed"] is True
    assert result["single_component_multireplica_allowed"] is True
    assert result["node_failover_allowed"] is True
    assert result["az_failover_allowed"] is True
    assert result["region_dr_allowed"] is True
    assert result["endpoint_failover_allowed"] is True
    assert result["restore_drill_allowed"] is True
    assert result["production_failover_allowed"] is False
    assert result["production_restore_allowed"] is False
    assert result["enterprise_ready_claim_allowed"] is False
    assert result["active_active_allowed"] is False
    assert result["blockers"] == []


def test_p29_invalid_production_and_enterprise_markers_are_not_allowed() -> None:
    sprint, adr = _complete_blocked_text()
    markers = _approval_markers()
    invalid = """
APPROVAL_CONFIRMED::P29_PRODUCTION_FAILOVER_APPROVED owner=SRE
APPROVAL_CONFIRMED::P29_PRODUCTION_RESTORE_APPROVED owner=SRE
APPROVAL_CONFIRMED::P29_ENTERPRISE_READY_APPROVED owner=Product
APPROVAL_CONFIRMED::P29_DIRECT_REPLICA_SCALE_APPROVED owner=Architecture
APPROVAL_CONFIRMED::P29_ACTIVE_ACTIVE_APPROVED owner=Architecture
"""

    result = p29.audit_preflight_texts(
        sprint + markers + invalid,
        adr + markers + invalid,
        _dependency_reports(ready=True),
        _static_safety(),
    )

    assert result["implementation_allowed"] is False
    assert result["errors"] == [
        "P29 must not approve production failover execution",
        "P29 must not approve production restore execution",
        "P29 must not declare Enterprise-ready",
        "P29 must not approve direct replica/worker scaling without state/lease/fencing proof",
        "P29 must not approve active-active or automatic cross-region write failover",
    ]


def test_p29_runtime_wiring_is_error_when_dependencies_are_blocked() -> None:
    sprint, adr = _complete_blocked_text()

    result = p29.audit_preflight_texts(
        sprint,
        adr,
        _dependency_reports(ready=False),
        _static_safety(runtime_wired=True),
    )

    assert result["implementation_allowed"] is False
    assert "P29 HA/DR runtime appears wired while prerequisites are missing" in result["errors"]
