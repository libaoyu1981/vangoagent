"""P29 in-memory restore orchestrator repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.resilience import RestorePlan


@dataclass
class InMemoryRestoreOrchestratorRepository:
    plans: dict[str, RestorePlan] = field(default_factory=dict)

    def put(self, plan: RestorePlan) -> None:
        self.plans[plan.restore_id] = plan

    def get(self, restore_id: str) -> RestorePlan:
        return self.plans[restore_id]
