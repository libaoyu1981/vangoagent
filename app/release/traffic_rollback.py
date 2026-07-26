"""P26 local traffic stop and pointer rollback proof."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.release.canary import (
    InFlightSessionPolicy,
    ROLLBACK_REVERSES_EFFECTS_CLAIM_ALLOWED,
    TrafficPolicyState,
)


@dataclass(frozen=True)
class TrafficRollbackResult:
    operation_ref: str
    previous_deployment_id: str
    traffic_state: TrafficPolicyState
    in_flight_session_policy: InFlightSessionPolicy
    control_state_reverted: bool
    in_flight_sessions: str
    outstanding_compensations: int
    manual_actions: int
    irreversible_effects: int
    verification_state: str
    fencing_token: str
    idempotency_key: str
    rollback_reverses_effects_claim_allowed: bool = ROLLBACK_REVERSES_EFFECTS_CLAIM_ALLOWED

    def __post_init__(self) -> None:
        if self.traffic_state != TrafficPolicyState.TRAFFIC_ROLLED_BACK:
            raise ValueError("traffic_rollback_result_requires_traffic_rolled_back_state")
        if not self.fencing_token or not self.idempotency_key:
            raise ValueError("traffic_rollback_requires_fencing_and_idempotency")
        if self.rollback_reverses_effects_claim_allowed:
            raise ValueError("traffic_pointer_rollback_must_not_claim_effect_reversal")

    @property
    def generic_green_allowed(self) -> bool:
        return (
            self.outstanding_compensations == 0
            and self.manual_actions == 0
            and self.irreversible_effects == 0
            and self.verification_state == "verification=passed"
        )

    def public(self) -> dict[str, Any]:
        return {
            "operation_ref": self.operation_ref,
            "previous_deployment_id": self.previous_deployment_id,
            "traffic_state": self.traffic_state.value,
            "control_state_reverted": self.control_state_reverted,
            "in_flight_sessions": self.in_flight_sessions,
            "in_flight_session_policy": self.in_flight_session_policy.value,
            "outstanding_compensations": self.outstanding_compensations,
            "manual_actions": self.manual_actions,
            "irreversible_effects": self.irreversible_effects,
            "verification_state": self.verification_state,
            "generic_green_allowed": self.generic_green_allowed,
            "rollback_reverses_effects_claim_allowed": self.rollback_reverses_effects_claim_allowed,
        }


def stop_new_traffic(*, operation_ref: str, previous_deployment_id: str, fencing_token: str, idempotency_key: str) -> TrafficRollbackResult:
    return TrafficRollbackResult(
        operation_ref=operation_ref,
        previous_deployment_id=previous_deployment_id,
        traffic_state=TrafficPolicyState.TRAFFIC_ROLLED_BACK,
        in_flight_session_policy=InFlightSessionPolicy.DRAIN,
        control_state_reverted=True,
        in_flight_sessions="drain",
        outstanding_compensations=1,
        manual_actions=0,
        irreversible_effects=0,
        verification_state="verification=pending",
        fencing_token=fencing_token,
        idempotency_key=idempotency_key,
    )
