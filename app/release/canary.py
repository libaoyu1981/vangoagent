"""P26 local Canary model proof.

This module does not execute production canary traffic. It models the state
machine, session policy and safety flags needed by P26-R0 contract tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from app.gateway.resource_scope import ResourceScope
from app.release.endpoint import VersionedTrafficPolicy


PRODUCTION_CANARY_ALLOWED = False
EXTERNAL_SEND_IN_SHADOW_ALLOWED = False
ROLLBACK_REVERSES_EFFECTS_CLAIM_ALLOWED = False
INCIDENT_CLOSE_ALLOWED = False


class TrafficPolicyState(StrEnum):
    CANARY = "canary"
    OBSERVING = "observing"
    PROMOTED = "promoted"
    TRAFFIC_ROLLED_BACK = "traffic_rolled_back"


class InFlightSessionPolicy(StrEnum):
    DRAIN = "drain"
    OLD_VERSION_COMPLETE = "old-version-complete"
    AUDITED_TERMINATE = "audited terminate"


@dataclass(frozen=True)
class CanaryPlan:
    plan_id: str
    scope: ResourceScope
    policy: VersionedTrafficPolicy
    state: TrafficPolicyState
    session_policy: InFlightSessionPolicy
    stop_thresholds: dict[str, float]
    observation_window: str
    memory_overlay: str
    knowledge_snapshot: str
    side_effect_inventory_ref: str
    effect_owner: str
    operation_ref: str
    audit_ref: str
    fencing_token: str
    idempotency_key: str
    external_send_allowed: bool = EXTERNAL_SEND_IN_SHADOW_ALLOWED
    production_canary_allowed: bool = PRODUCTION_CANARY_ALLOWED
    rollback_reverses_effects_claim_allowed: bool = ROLLBACK_REVERSES_EFFECTS_CLAIM_ALLOWED
    incident_close_allowed: bool = INCIDENT_CLOSE_ALLOWED
    immutable_knowledge_snapshot: bool = True
    prod_registry_index_changed: bool = False
    metadata: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.scope.assert_same_authority(self.policy.endpoint.scope)
        if not self.fencing_token or not self.idempotency_key:
            raise ValueError("canary_requires_fencing_and_idempotency")
        if not self.side_effect_inventory_ref or not self.effect_owner:
            raise ValueError("canary_requires_side_effect_inventory_and_owner")
        if not self.memory_overlay or not self.knowledge_snapshot:
            raise ValueError("canary_requires_memory_overlay_and_knowledge_snapshot")
        if self.external_send_allowed:
            raise ValueError("shadow_external_send_must_remain_disabled")
        if self.production_canary_allowed:
            raise ValueError("production_canary_not_approved")

    def public(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "scope": self.scope.normalized(),
            "state": self.state.value,
            "session_policy": self.session_policy.value,
            "stop_thresholds": dict(self.stop_thresholds),
            "observation_window": self.observation_window,
            "memory_overlay": self.memory_overlay,
            "knowledge_snapshot": self.knowledge_snapshot,
            "immutable_knowledge_snapshot": self.immutable_knowledge_snapshot,
            "prod_registry_index_changed": self.prod_registry_index_changed,
            "side_effect_inventory_ref": self.side_effect_inventory_ref,
            "effect_owner": self.effect_owner,
            "operation_ref": self.operation_ref,
            "audit_ref": self.audit_ref,
            "fencing_token": self.fencing_token,
            "idempotency_key": self.idempotency_key,
            "production_canary_allowed": self.production_canary_allowed,
            "external_send_in_shadow_allowed": self.external_send_allowed,
            "rollback_reverses_effects_claim_allowed": self.rollback_reverses_effects_claim_allowed,
            "incident_close_allowed": self.incident_close_allowed,
            "metadata": dict(self.metadata),
        }


assert PRODUCTION_CANARY_ALLOWED is False
assert EXTERNAL_SEND_IN_SHADOW_ALLOWED is False
assert ROLLBACK_REVERSES_EFFECTS_CLAIM_ALLOWED is False
assert INCIDENT_CLOSE_ALLOWED is False
