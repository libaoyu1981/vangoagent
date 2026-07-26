"""P24 in-memory Dataset repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.evaluation.dataset import EvaluationDataset
from app.gateway.resource_scope import ResourceScope


@dataclass
class InMemoryDatasetRepository:
    datasets: dict[tuple[str, str], EvaluationDataset] = field(default_factory=dict)

    def put(self, dataset: EvaluationDataset) -> None:
        self.datasets[(dataset.dataset_id, dataset.dataset_version)] = dataset

    def get(self, dataset_id: str, dataset_version: str, *, scope: ResourceScope) -> EvaluationDataset:
        dataset = self.datasets[(dataset_id, dataset_version)]
        scope.assert_same_authority(dataset.scope)
        return dataset
