"""P29 in-memory failover experiment repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.resilience import EndpointFailoverPlan, FailureExperiment


@dataclass
class InMemoryFailoverRepository:
    experiments: dict[str, FailureExperiment] = field(default_factory=dict)
    endpoint_plans: dict[str, EndpointFailoverPlan] = field(default_factory=dict)

    def put_experiment(self, item: FailureExperiment) -> None:
        self.experiments[item.name] = item

    def put_endpoint_plan(self, item: EndpointFailoverPlan) -> None:
        self.endpoint_plans[item.endpoint_id] = item

    def list_experiments(self) -> tuple[FailureExperiment, ...]:
        return tuple(self.experiments.values())

    def get_endpoint_plan(self, endpoint_id: str) -> EndpointFailoverPlan:
        return self.endpoint_plans[endpoint_id]
