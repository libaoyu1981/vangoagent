"""P26 Canary/Recovery service proof.

No route is registered here. The service exposes local proof helpers only.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.release.canary import CanaryPlan
from app.release.effect_recovery import EffectJournalEntry, RecoveryVerification
from app.release.shadow_replay import ShadowReplayPlan, simulate_shadow_replay
from app.release.traffic_rollback import stop_new_traffic


@dataclass(frozen=True)
class CanaryRecoveryProofService:
    plan: CanaryPlan

    def shadow_preview(self, shadow: ShadowReplayPlan) -> dict[str, Any]:
        return simulate_shadow_replay(shadow)

    def stop_traffic_preview(self, *, operation_ref: str, previous_deployment_id: str) -> dict[str, Any]:
        result = stop_new_traffic(
            operation_ref=operation_ref,
            previous_deployment_id=previous_deployment_id,
            fencing_token=self.plan.fencing_token,
            idempotency_key=self.plan.idempotency_key,
        )
        return result.public()

    def recovery_preview(
        self,
        *,
        verification: RecoveryVerification,
        effects: tuple[EffectJournalEntry, ...],
    ) -> dict[str, Any]:
        return verification.public(effects)
