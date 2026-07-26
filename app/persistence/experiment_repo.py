"""P24 in-memory Experiment repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.evaluation.experiment import EvaluationExperiment, ExperimentResult
from app.gateway.resource_scope import ResourceScope


@dataclass
class InMemoryExperimentRepository:
    experiments: dict[tuple[str, str], EvaluationExperiment] = field(default_factory=dict)
    results: dict[tuple[str, str], ExperimentResult] = field(default_factory=dict)

    def put_experiment(self, experiment: EvaluationExperiment) -> None:
        self.experiments[(experiment.experiment_id, experiment.experiment_version)] = experiment

    def get_experiment(self, experiment_id: str, experiment_version: str, *, scope: ResourceScope) -> EvaluationExperiment:
        experiment = self.experiments[(experiment_id, experiment_version)]
        scope.assert_same_authority(experiment.scope)
        return experiment

    def put_result(self, result: ExperimentResult) -> None:
        self.results[(result.result_id, result.result_version)] = result
