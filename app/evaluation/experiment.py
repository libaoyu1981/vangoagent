"""P24 Experiment contract proof."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Mapping

from app.gateway.resource_scope import ResourceScope
from app.evaluation.dataset import EvaluationDataset, P24_EVALUATION_CONTRACT_VERSION
from app.evaluation.evaluator import EvaluationScore


@dataclass(frozen=True)
class RuntimeEnvironmentSnapshot:
    environment_id: str
    tool_versions: Mapping[str, str]
    model_versions: Mapping[str, str]
    policy_versions: Mapping[str, str]
    checksum: str

    def public(self) -> dict[str, Any]:
        return {
            "environment_id": self.environment_id,
            "tool_versions": dict(self.tool_versions),
            "model_versions": dict(self.model_versions),
            "policy_versions": dict(self.policy_versions),
            "checksum": self.checksum,
        }


@dataclass(frozen=True)
class EvaluationExperiment:
    experiment_id: str
    experiment_version: str
    scope: ResourceScope
    candidate_revision_id: str
    baseline_revision_id: str
    dataset: EvaluationDataset
    evaluator_versions: tuple[str, ...]
    runtime_snapshot: RuntimeEnvironmentSnapshot
    seed: int
    config: Mapping[str, Any]
    created_at: datetime
    contract_version: str = P24_EVALUATION_CONTRACT_VERSION

    def __post_init__(self) -> None:
        self.scope.assert_same_authority(self.dataset.scope)
        if self.candidate_revision_id == self.baseline_revision_id:
            raise ValueError("candidate_and_baseline_revision_must_differ")

    @property
    def reproducible_checksum(self) -> str:
        payload = {
            "experiment_id": self.experiment_id,
            "experiment_version": self.experiment_version,
            "scope": self.scope.normalized(),
            "candidate_revision_id": self.candidate_revision_id,
            "baseline_revision_id": self.baseline_revision_id,
            "dataset": (self.dataset.dataset_id, self.dataset.dataset_version, self.dataset.digest),
            "evaluator_versions": self.evaluator_versions,
            "runtime_snapshot": self.runtime_snapshot.public(),
            "seed": self.seed,
            "config": self.config,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()

    def public(self) -> dict[str, Any]:
        return {
            "experiment_id": self.experiment_id,
            "experiment_version": self.experiment_version,
            "scope": self.scope.normalized(),
            "candidate_revision_id": self.candidate_revision_id,
            "baseline_revision_id": self.baseline_revision_id,
            "dataset_ref": {
                "dataset_id": self.dataset.dataset_id,
                "dataset_version": self.dataset.dataset_version,
                "digest": self.dataset.digest,
            },
            "evaluator_versions": list(self.evaluator_versions),
            "runtime_snapshot": self.runtime_snapshot.public(),
            "seed": self.seed,
            "config_checksum": hashlib.sha256(json.dumps(self.config, sort_keys=True).encode("utf-8")).hexdigest(),
            "reproducible_checksum": self.reproducible_checksum,
            "created_at": (self.created_at if self.created_at.tzinfo else self.created_at.replace(tzinfo=UTC)).isoformat(),
            "contract_version": self.contract_version,
        }


@dataclass(frozen=True)
class ExperimentResult:
    result_id: str
    result_version: str
    experiment: EvaluationExperiment
    scores: tuple[EvaluationScore, ...]
    generated_at: datetime

    def public(self) -> dict[str, Any]:
        return {
            "result_id": self.result_id,
            "result_version": self.result_version,
            "experiment_ref": {
                "experiment_id": self.experiment.experiment_id,
                "experiment_version": self.experiment.experiment_version,
                "reproducible_checksum": self.experiment.reproducible_checksum,
            },
            "scores": [score.public() for score in self.scores],
            "generated_at": (self.generated_at if self.generated_at.tzinfo else self.generated_at.replace(tzinfo=UTC)).isoformat(),
            "content_included": False,
        }
