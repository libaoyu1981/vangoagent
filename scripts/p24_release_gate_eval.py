"""Read-only P24 Release Gate evidence helper.

This helper emits decision input only.  It does not enforce Release Gate
results, deploy, rollback or change traffic.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime

from app.evaluation.evaluator import EvaluationScore, ScoreState
from app.evaluation.release_gate import ReleaseGateEvidence


def build_fixture_gate_input() -> dict[str, object]:
    score = EvaluationScore(
        metric_name="task_success",
        value=0.9,
        state=ScoreState.OK,
        sample_count=10,
        denominator=10,
        coverage=1.0,
        confidence_interval=(0.8, 1.0),
        evaluator_id="eval-rule",
        evaluator_version="v1",
        source="fixture",
    )
    evidence = ReleaseGateEvidence(
        gate_id="gate-quality",
        gate_version="v1",
        project_id="project-1",
        agent_id="agent-1",
        environment_id="env-1",
        revision_id="rev-1",
        endpoint_id="endpoint-1",
        dataset_ref="dataset-1:v1",
        experiment_ref="experiment-1:v1",
        scores=(score,),
        generated_at=datetime.now(UTC),
        source_watermark=datetime.now(UTC).isoformat(),
    )
    return evidence.decision_input()


def main() -> int:
    parser = argparse.ArgumentParser(description="Emit P24 Release Gate decision input fixture.")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.parse_args()
    print(json.dumps(build_fixture_gate_input(), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
