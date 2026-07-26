"""P24 Release Gate evidence contract proof.

P24 emits decision input only.  It does not enforce Release Gate decisions and
does not trigger deployment, rollback or traffic changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from app.evaluation.dataset import P24_EVALUATION_CONTRACT_VERSION
from app.evaluation.evaluator import EvaluationScore, EvaluatorDefinition, ScoreState


RELEASE_GATE_ENFORCEMENT_ALLOWED = False
DEFAULT_GATE_THRESHOLD = 0.8


class GateDecision(StrEnum):
    PASS_INPUT = "pass_input"
    FAIL_INPUT = "fail_input"
    NEEDS_OVERRIDE = "needs_override"


@dataclass(frozen=True)
class ReleaseGateEvidence:
    gate_id: str
    gate_version: str
    project_id: str
    agent_id: str
    environment_id: str
    revision_id: str
    endpoint_id: str
    dataset_ref: str
    experiment_ref: str
    scores: tuple[EvaluationScore, ...]
    generated_at: datetime
    source_watermark: str
    override_actor: str | None = None
    override_reason: str | None = None
    override_ticket: str | None = None
    audit_ref: str | None = None
    contract_version: str = P24_EVALUATION_CONTRACT_VERSION

    def decision_input(
        self,
        *,
        evaluator: EvaluatorDefinition | None = None,
        threshold: float | None = None,
    ) -> dict[str, Any]:
        if threshold is not None:
            effective_threshold = threshold
            threshold_source = "explicit"
        elif evaluator is not None:
            effective_threshold = evaluator.threshold
            threshold_source = f"evaluator:{evaluator.evaluator_id}:{evaluator.evaluator_version}"
        else:
            effective_threshold = DEFAULT_GATE_THRESHOLD
            threshold_source = "default"
        if not self.scores:
            # No evidence must never pass the gate input silently.
            decision = GateDecision.NEEDS_OVERRIDE
            decision_reason = "no_evidence"
        elif any(score.state != ScoreState.OK for score in self.scores):
            decision = GateDecision.NEEDS_OVERRIDE
            decision_reason = "non_ok_score_state"
        elif any(score.value is not None and score.value < effective_threshold for score in self.scores):
            decision = GateDecision.FAIL_INPUT
            decision_reason = "below_threshold"
        else:
            decision = GateDecision.PASS_INPUT
            decision_reason = "all_scores_ok"
        return {
            "gate_id": self.gate_id,
            "gate_version": self.gate_version,
            "scope": {
                "project_id": self.project_id,
                "agent_id": self.agent_id,
                "environment_id": self.environment_id,
                "revision_id": self.revision_id,
                "endpoint_id": self.endpoint_id,
            },
            "dataset_ref": self.dataset_ref,
            "experiment_ref": self.experiment_ref,
            "scores": [score.public() for score in self.scores],
            "decision": decision.value,
            "decision_reason": decision_reason,
            "threshold": effective_threshold,
            "threshold_source": threshold_source,
            "enforcement_allowed": RELEASE_GATE_ENFORCEMENT_ALLOWED,
            "override": {
                "actor": self.override_actor,
                "reason": self.override_reason,
                "ticket": self.override_ticket,
                "audit_ref": self.audit_ref,
            },
            "generated_at": (self.generated_at if self.generated_at.tzinfo else self.generated_at.replace(tzinfo=UTC)).isoformat(),
            "source_watermark": self.source_watermark,
            "content_included": False,
            "contract_version": self.contract_version,
        }


assert RELEASE_GATE_ENFORCEMENT_ALLOWED is False
