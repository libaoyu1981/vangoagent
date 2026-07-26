"""P24 Evaluator and score semantics proof."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Mapping

from app.evaluation.dataset import P24_EVALUATION_CONTRACT_VERSION


ONLINE_EVALUATOR_RUNTIME_ALLOWED = False
PRODUCTION_SAMPLING_ALLOWED = False


class EvaluatorKind(StrEnum):
    CODE = "code"
    RULE = "rule"
    LLM_AS_JUDGE = "llm-as-judge"
    HUMAN = "human"


class ScoreState(StrEnum):
    OK = "ok"
    EMPTY = "empty"
    FORBIDDEN = "forbidden"
    FAILED = "failed"
    PARTIAL = "partial"


@dataclass(frozen=True)
class EvaluatorDefinition:
    evaluator_id: str
    evaluator_version: str
    kind: EvaluatorKind
    owner: str
    input_policy: str
    output_schema: str
    threshold: float
    cost_policy: str
    metrics: tuple[str, ...]
    contract_version: str = P24_EVALUATION_CONTRACT_VERSION

    def public(self) -> dict[str, Any]:
        return {
            "evaluator_id": self.evaluator_id,
            "evaluator_version": self.evaluator_version,
            "kind": self.kind.value,
            "owner": self.owner,
            "input_policy": self.input_policy,
            "output_schema": self.output_schema,
            "threshold": self.threshold,
            "cost_policy": self.cost_policy,
            "metrics": list(self.metrics),
            "contract_version": self.contract_version,
        }


@dataclass(frozen=True)
class EvaluationScore:
    metric_name: str
    value: float | None
    state: ScoreState
    sample_count: int
    denominator: int
    coverage: float
    confidence_interval: tuple[float, float] | None
    evaluator_id: str
    evaluator_version: str
    source: str
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.state != ScoreState.OK and self.value == 0:
            raise ValueError("empty_forbidden_or_failed_score_must_not_be_zero_filled")
        if self.denominator < self.sample_count:
            raise ValueError("score_denominator_must_cover_sample_count")
        if self.coverage < 0 or self.coverage > 1:
            raise ValueError("score_coverage_must_be_between_0_and_1")

    def public(self) -> dict[str, Any]:
        return {
            "metric_name": self.metric_name,
            "value": self.value,
            "state": self.state.value,
            "sample_count": self.sample_count,
            "denominator": self.denominator,
            "coverage": self.coverage,
            "confidence_interval": list(self.confidence_interval) if self.confidence_interval else None,
            "evaluator_id": self.evaluator_id,
            "evaluator_version": self.evaluator_version,
            "source": self.source,
            "reason": self.reason,
            "content_included": False,
        }


def score_from_boolean_results(
    *,
    metric_name: str,
    results: tuple[bool, ...],
    evaluator: EvaluatorDefinition,
    source: str,
) -> EvaluationScore:
    if not results:
        return EvaluationScore(
            metric_name=metric_name,
            value=None,
            state=ScoreState.EMPTY,
            sample_count=0,
            denominator=0,
            coverage=0.0,
            confidence_interval=None,
            evaluator_id=evaluator.evaluator_id,
            evaluator_version=evaluator.evaluator_version,
            source=source,
            reason="no_samples",
        )
    value = sum(1 for item in results if item) / len(results)
    # Fixture Wilson-like conservative interval placeholder; explicit and versioned.
    lower = max(value - 0.1, 0.0)
    upper = min(value + 0.1, 1.0)
    return EvaluationScore(
        metric_name=metric_name,
        value=value,
        state=ScoreState.OK,
        sample_count=len(results),
        denominator=len(results),
        coverage=1.0,
        confidence_interval=(lower, upper),
        evaluator_id=evaluator.evaluator_id,
        evaluator_version=evaluator.evaluator_version,
        source=source,
    )


def assert_no_sensitive_metric_labels(labels: Mapping[str, str]) -> None:
    for key, value in labels.items():
        lowered = f"{key}:{value}".lower()
        if any(term in lowered for term in ("prompt", "response", "rag", "im_body", "secret", "token", "email", "tenant")):
            raise ValueError("judge_input_output_or_sensitive_label_forbidden")


assert ONLINE_EVALUATOR_RUNTIME_ALLOWED is False
assert PRODUCTION_SAMPLING_ALLOWED is False
