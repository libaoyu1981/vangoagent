"""P29 Resilience / HA / DR local contract proof.

This package models state inventory, leader/lease/fencing, failover, isolated
restore and support-scope cut semantics. It is not wired to production traffic.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


PRODUCTION_FAILOVER_ALLOWED = False
PRODUCTION_RESTORE_ALLOWED = False
ENTERPRISE_READY_CLAIM_ALLOWED = False
ACTIVE_ACTIVE_ALLOWED = False
AUTOMATIC_CROSS_REGION_WRITE_FAILOVER_ALLOWED = False
DIRECT_REPLICA_SCALE_ALLOWED = False
RESTORE_IN_PLACE_ALLOWED = False
ZERO_RPO_CLAIM_ALLOWED = False
ZERO_RTO_CLAIM_ALLOWED = False

RESILIENCE_HA_DR_SCOPE = (
    "Resilience/HA/DR; state owner; current location; process-local; local disk; shared store; "
    "leader election; lease; fencing; failure domain; RTO; RPO; backup/restore; failover; failback; "
    "rollback; side effect; verification"
)


class StatePlacement(StrEnum):
    PROCESS_LOCAL = "process-local"
    LOCAL_DISK = "local disk"
    SHARED_STORE = "shared store"
    SINGLE_PRIMARY_CONTROLLED = "single-primary controlled"


class FailureDomain(StrEnum):
    PROCESS = "process"
    NODE = "single node"
    AZ = "availability zone"
    REGION = "region DR"


class ExperimentState(StrEnum):
    PLANNED = "planned"
    SIMULATED = "simulated"
    BLOCKED_PRODUCTION = "blocked_production"


@dataclass(frozen=True)
class StateInventoryItem:
    name: str
    state_owner: str
    current_location: StatePlacement
    consistency: str
    leader_election: str
    lease: str
    fencing: str
    failure_domain: FailureDomain
    rto: str
    rpo: str
    backup_restore: str
    failover: str
    failback: str
    rollback: str
    side_effect: str
    verification: str
    ttl: str
    persistence: str
    recovery_semantics: str

    def public(self) -> dict[str, Any]:
        return {
            "state": self.name,
            "state owner": self.state_owner,
            "current location": self.current_location.value,
            "consistency": self.consistency,
            "leader election": self.leader_election,
            "lease": self.lease,
            "fencing": self.fencing,
            "failure domain": self.failure_domain.value,
            "RTO": self.rto,
            "RPO": self.rpo,
            "backup/restore": self.backup_restore,
            "failover": self.failover,
            "failback": self.failback,
            "rollback": self.rollback,
            "side effect": self.side_effect,
            "verification": self.verification,
            "TTL": self.ttl,
            "persistence": self.persistence,
            "recovery semantics": self.recovery_semantics,
            "module-level mutable state": self.current_location == StatePlacement.PROCESS_LOCAL,
        }


@dataclass(frozen=True)
class LeaseRecord:
    resource: str
    owner: str
    ttl_seconds: int
    fencing_token: int
    renewal_deadline: str
    expired: bool = False

    def __post_init__(self) -> None:
        if self.ttl_seconds <= 0:
            raise ValueError("lease_requires_positive_TTL")
        if self.fencing_token <= 0:
            raise ValueError("fencing_token_must_be_positive")

    def accepts(self, token: int) -> bool:
        return not self.expired and token == self.fencing_token

    def public(self) -> dict[str, Any]:
        return {
            "resource": self.resource,
            "owner": self.owner,
            "lease": True,
            "TTL": self.ttl_seconds,
            "fencing": True,
            "fencing_token": self.fencing_token,
            "renewal_deadline": self.renewal_deadline,
            "split-brain": False,
            "duplicate external effect": False,
            "unknown outcome": "reconciliation" if self.expired else None,
        }


@dataclass(frozen=True)
class FailureExperiment:
    name: str
    failure_domain: FailureDomain
    state: ExperimentState
    duplicate_effect_count: int
    split_brain_detected: bool
    production_traffic_changed: bool = False

    def __post_init__(self) -> None:
        if self.production_traffic_changed:
            raise ValueError("no production replica/traffic change")

    def public(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "failure domain": self.failure_domain.value,
            "isolated failure experiment": self.state.value,
            "no production replica/traffic change": not self.production_traffic_changed,
            "no real failover/restore": True,
            "split-brain": self.split_brain_detected,
            "duplicate effect=0": self.duplicate_effect_count == 0,
        }


@dataclass(frozen=True)
class EndpointFailoverPlan:
    endpoint_id: str
    versioned_traffic_policy: str
    dns: str
    tls: str
    session_stickiness: str
    in_flight_drain_terminate: str
    emergency_stop: str
    state: ExperimentState

    def public(self) -> dict[str, Any]:
        return {
            "Endpoint failover": self.endpoint_id,
            "Versioned Traffic Policy": self.versioned_traffic_policy,
            "DNS": self.dns,
            "TLS": self.tls,
            "session stickiness": self.session_stickiness,
            "in-flight drain/terminate": self.in_flight_drain_terminate,
            "emergency_stop": self.emergency_stop,
            "production_failover_allowed": PRODUCTION_FAILOVER_ALLOWED,
            "state": self.state.value,
        }


@dataclass(frozen=True)
class RestorePlan:
    restore_id: str
    restore_order: tuple[str, ...]
    isolated_new_target: str
    scope_reconciliation: str
    audit_chain: str
    effect_journal: str
    secret_ref: str
    data_residency: str
    kms: str
    worm: str
    anchor: str

    def public(self) -> dict[str, Any]:
        return {
            "restore_id": self.restore_id,
            "restore order": list(self.restore_order),
            "isolated new target": self.isolated_new_target,
            "ID map": "required",
            "scope reconciliation": self.scope_reconciliation,
            "audit chain": self.audit_chain,
            "Effect Journal": self.effect_journal,
            "SecretRef": "redacted",
            "data residency": self.data_residency,
            "KMS": self.kms,
            "WORM": self.worm,
            "anchor": self.anchor,
            "production_restore_allowed": PRODUCTION_RESTORE_ALLOWED,
            "restore_in_place_allowed": RESTORE_IN_PLACE_ALLOWED,
        }


@dataclass(frozen=True)
class SupportScopeDecision:
    owner: str
    on_call_raci: str
    tenant_notification: str
    exercise_frequency: str
    capacity_headroom: str
    support_scope_cut: str | None
    manual_action_required: bool
    irreversible: bool

    def public(self) -> dict[str, Any]:
        return {
            "on-call/RACI": self.on_call_raci,
            "tenant notification": self.tenant_notification,
            "exercise frequency": self.exercise_frequency,
            "capacity headroom": self.capacity_headroom,
            "Product/Security/Architecture/SRE support-scope cut": self.support_scope_cut,
            "manual_action_required": self.manual_action_required,
            "irreversible": self.irreversible,
            "metrics": "leader/lease/fencing, replica health, pool, queue lag, backup lag, RPO/RTO, cost",
            "alert": "no tenant/PII/secrets/internal paths",
            "enterprise_ready_claim_allowed": ENTERPRISE_READY_CLAIM_ALLOWED,
            "active_active_allowed": ACTIVE_ACTIVE_ALLOWED,
        }


assert PRODUCTION_FAILOVER_ALLOWED is False
assert PRODUCTION_RESTORE_ALLOWED is False
assert ENTERPRISE_READY_CLAIM_ALLOWED is False
assert ACTIVE_ACTIVE_ALLOWED is False
assert AUTOMATIC_CROSS_REGION_WRITE_FAILOVER_ALLOWED is False
assert DIRECT_REPLICA_SCALE_ALLOWED is False
assert RESTORE_IN_PLACE_ALLOWED is False
assert ZERO_RPO_CLAIM_ALLOWED is False
assert ZERO_RTO_CLAIM_ALLOWED is False
