"""P24 aggregate in-memory Evaluation repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.evaluation.evaluator import EvaluatorDefinition


@dataclass
class InMemoryEvaluationRepository:
    evaluators: dict[tuple[str, str], EvaluatorDefinition] = field(default_factory=dict)

    def put_evaluator(self, evaluator: EvaluatorDefinition) -> None:
        self.evaluators[(evaluator.evaluator_id, evaluator.evaluator_version)] = evaluator

    def get_evaluator(self, evaluator_id: str, evaluator_version: str) -> EvaluatorDefinition:
        return self.evaluators[(evaluator_id, evaluator_version)]
