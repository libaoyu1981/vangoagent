"""P30 Enterprise Rollout proof service.

No FastAPI route is registered here. This service is a local proof object only:
Enterprise-ready remains blocked, GA cohort is not enabled, no 90-day timer is
started and no legacy route/API/code/data is deleted.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.enterprise_rollout import (
    COHORT_EXPANSION_ALLOWED,
    CONTROLLED_BIAO_PRODUCTION_OBSERVATION_ALLOWED,
    ENTERPRISE_READY_CLAIM_ALLOWED,
    GA_TIMER_START_ALLOWED,
    LEGACY_DELETION_ALLOWED,
    LIVE_FLAG_ENABLED,
    P31_REMOVAL_ALLOWED,
    BiaoProductionObservationPlan,
    CohortLayer,
    GaActionMatrixRow,
    LegacyTrafficObservationRule,
    LegacyTrafficRecord,
    MultiTenantValidationPlan,
    P31InputPackageProof,
    RolloutStopPolicy,
)


@dataclass(frozen=True)
class EnterpriseRolloutProofService:
    cohorts: tuple[CohortLayer, ...]
    ga_action_matrix: tuple[GaActionMatrixRow, ...]
    multitenant_validation: MultiTenantValidationPlan
    stop_policy: RolloutStopPolicy
    legacy_records: tuple[LegacyTrafficRecord, ...]
    legacy_observation_rule: LegacyTrafficObservationRule
    p31_input: P31InputPackageProof
    biao_observation: BiaoProductionObservationPlan | None = None

    def public(self) -> dict[str, Any]:
        return {
            "Enterprise Rollout Plan": [item.public() for item in self.cohorts],
            "GA Action Support Matrix": [item.public() for item in self.ga_action_matrix],
            "isolated multi-tenant validation": self.multitenant_validation.public(),
            "automatic stop": self.stop_policy.public(),
            "legacy traffic observability": [item.public() for item in self.legacy_records],
            "90-day rule": self.legacy_observation_rule.public(),
            "P31": self.p31_input.public(),
            "P30-R1 biao production observation": self.biao_observation.public() if self.biao_observation else None,
            "P08_ENTERPRISE_GATE": "blocked",
            "Enterprise-ready blocked": True,
            "not GA": True,
            "controlled_biao_production_observation_allowed": CONTROLLED_BIAO_PRODUCTION_OBSERVATION_ALLOWED,
            "live_flag_enabled": LIVE_FLAG_ENABLED,
            "cohort_expansion_allowed": COHORT_EXPANSION_ALLOWED,
            "enterprise_ready_claim_allowed": ENTERPRISE_READY_CLAIM_ALLOWED,
            "ga_timer_start_allowed": GA_TIMER_START_ALLOWED,
            "legacy_deletion_allowed": LEGACY_DELETION_ALLOWED,
            "p31_removal_allowed": P31_REMOVAL_ALLOWED,
            "no sensitive body": True,
        }


assert COHORT_EXPANSION_ALLOWED is False
assert CONTROLLED_BIAO_PRODUCTION_OBSERVATION_ALLOWED is True
assert ENTERPRISE_READY_CLAIM_ALLOWED is False
assert GA_TIMER_START_ALLOWED is False
assert LEGACY_DELETION_ALLOWED is False
assert P31_REMOVAL_ALLOWED is False
assert LIVE_FLAG_ENABLED is False
