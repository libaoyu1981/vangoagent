"""P26 in-memory Canary repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.gateway.resource_scope import ResourceScope
from app.release.canary import CanaryPlan


@dataclass
class InMemoryCanaryRepository:
    plans: dict[str, CanaryPlan] = field(default_factory=dict)

    def put(self, plan: CanaryPlan) -> None:
        if plan.plan_id in self.plans:
            raise ValueError("canary_plan_duplicate")
        self.plans[plan.plan_id] = plan

    def get(self, plan_id: str, *, scope: ResourceScope) -> CanaryPlan:
        plan = self.plans[plan_id]
        scope.assert_same_authority(plan.scope)
        return plan
