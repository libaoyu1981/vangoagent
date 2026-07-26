"""P29 Resilience/HA/DR service proof.

No FastAPI route is registered here. Production failover, production restore,
replica scaling and Enterprise-ready claims remain disabled.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.resilience import (
    ACTIVE_ACTIVE_ALLOWED,
    ENTERPRISE_READY_CLAIM_ALLOWED,
    PRODUCTION_FAILOVER_ALLOWED,
    PRODUCTION_RESTORE_ALLOWED,
    EndpointFailoverPlan,
    FailureExperiment,
    LeaseRecord,
    RestorePlan,
    StateInventoryItem,
    SupportScopeDecision,
)


@dataclass(frozen=True)
class ResilienceProofService:
    inventory: tuple[StateInventoryItem, ...]
    lease: LeaseRecord
    experiments: tuple[FailureExperiment, ...]
    endpoint_failover: EndpointFailoverPlan
    restore: RestorePlan
    support_scope: SupportScopeDecision

    def public(self) -> dict[str, Any]:
        return {
            "state inventory": [item.public() for item in self.inventory],
            "leader/lease/fencing": self.lease.public(),
            "isolated failure experiment": [item.public() for item in self.experiments],
            "Endpoint failover": self.endpoint_failover.public(),
            "restore to isolated new target": self.restore.public(),
            "support_scope": self.support_scope.public(),
            "production_failover_allowed": PRODUCTION_FAILOVER_ALLOWED,
            "production_restore_allowed": PRODUCTION_RESTORE_ALLOWED,
            "enterprise_ready_claim_allowed": ENTERPRISE_READY_CLAIM_ALLOWED,
            "active_active_allowed": ACTIVE_ACTIVE_ALLOWED,
        }


assert PRODUCTION_FAILOVER_ALLOWED is False
assert PRODUCTION_RESTORE_ALLOWED is False
assert ENTERPRISE_READY_CLAIM_ALLOWED is False
assert ACTIVE_ACTIVE_ALLOWED is False
