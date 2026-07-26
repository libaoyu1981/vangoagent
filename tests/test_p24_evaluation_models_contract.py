from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.evaluation.annotation import AnnotationState, AnnotationTask
from app.evaluation.dataset import (
    ContentReference,
    DataClassification,
    EvaluationDataset,
    EvaluationExample,
    ExampleProvenance,
    ExampleSourceType,
    content_digest_for_fixture,
)
from app.evaluation.evaluator import (
    ONLINE_EVALUATOR_RUNTIME_ALLOWED,
    PRODUCTION_SAMPLING_ALLOWED,
    EvaluatorDefinition,
    EvaluatorKind,
    ScoreState,
    assert_no_sensitive_metric_labels,
    score_from_boolean_results,
)
from app.evaluation.experiment import EvaluationExperiment, ExperimentResult, RuntimeEnvironmentSnapshot
from app.evaluation.online_monitor import BudgetDecision, OnlineMonitorBudget
from app.evaluation.release_gate import RELEASE_GATE_ENFORCEMENT_ALLOWED, ReleaseGateEvidence
from app.gateway.resource_scope import ResourceScope, ScopeLevel
from app.persistence.annotation_repo import InMemoryAnnotationRepository
from app.persistence.dataset_repo import InMemoryDatasetRepository
from app.persistence.evaluation_repo import InMemoryEvaluationRepository
from app.persistence.experiment_repo import InMemoryExperimentRepository


ROOT = Path(__file__).resolve().parents[1]


def _scope(project_id: str = "project-1") -> ResourceScope:
    return ResourceScope(
        scope_level=ScopeLevel.AGENT,
        tenant_id="tenant-1",
        project_id=project_id,
        agent_id="agent-1",
        environment_id="env-1",
    )


def _content_ref() -> ContentReference:
    return ContentReference(
        content_ref="contentref://dataset/example-1",
        digest=content_digest_for_fixture("fixture"),
        classification=DataClassification.SENSITIVE,
        retention_policy="p24-fixture-retention",
        consent_ref="consent-1",
    )


def _example(scope: ResourceScope | None = None) -> EvaluationExample:
    return EvaluationExample(
        example_id="example-1",
        example_version="v1",
        scope=scope or _scope(),
        provenance=ExampleProvenance(
            source_type=ExampleSourceType.TRACE,
            source_id="trace-1",
            source_trace_id="trace-1",
            source_span_id="span-1",
            primary_interactions=2,
        ),
        content=_content_ref(),
        created_at=datetime.now(UTC),
        audit_ref="audit-1",
    )


def _dataset(scope: ResourceScope | None = None) -> EvaluationDataset:
    effective_scope = scope or _scope()
    return EvaluationDataset(
        dataset_id="dataset-1",
        dataset_version="v1",
        scope=effective_scope,
        owner="data-owner",
        examples=(_example(effective_scope),),
        created_at=datetime.now(UTC),
        allowed_actions=("dataset.read",),
    )


def _evaluator() -> EvaluatorDefinition:
    return EvaluatorDefinition(
        evaluator_id="eval-rule",
        evaluator_version="v1",
        kind=EvaluatorKind.RULE,
        owner="qa",
        input_policy="metadata-only",
        output_schema="score-v1",
        threshold=0.8,
        cost_policy="fixture-zero-cost",
        metrics=("task success", "tool selection", "argument correctness", "groundedness", "citation", "no-answer", "safety", "latency", "cost"),
    )


def _experiment(dataset: EvaluationDataset | None = None) -> EvaluationExperiment:
    effective_dataset = dataset or _dataset()
    return EvaluationExperiment(
        experiment_id="experiment-1",
        experiment_version="v1",
        scope=effective_dataset.scope,
        candidate_revision_id="rev-candidate",
        baseline_revision_id="rev-baseline",
        dataset=effective_dataset,
        evaluator_versions=("eval-rule:v1",),
        runtime_snapshot=RuntimeEnvironmentSnapshot(
            environment_id="env-1",
            tool_versions={"tool": "v1"},
            model_versions={"model": "v1"},
            policy_versions={"policy": "v1"},
            checksum="snapshot-checksum",
        ),
        seed=42,
        config={"temperature": 0},
        created_at=datetime.now(UTC),
    )


def _evidence(scores: tuple) -> ReleaseGateEvidence:
    return ReleaseGateEvidence(
        gate_id="gate-1",
        gate_version="v1",
        project_id="project-1",
        agent_id="agent-1",
        environment_id="env-1",
        revision_id="rev-1",
        endpoint_id="endpoint-1",
        dataset_ref="dataset-1:v1",
        experiment_ref="experiment-1:v1",
        scores=scores,
        generated_at=datetime.now(UTC),
        source_watermark=datetime.now(UTC).isoformat(),
    )


def test_dataset_example_provenance_content_ref_and_two_interaction_limit() -> None:
    example = _example()
    dataset = _dataset()

    assert example.public()["content_included"] is False
    assert dataset.public()["content_included"] is False
    assert dataset.public()["example_count"] == 1
    with pytest.raises(ValueError, match="within_two"):
        ExampleProvenance(
            source_type=ExampleSourceType.TRACE,
            source_id="trace-1",
            source_trace_id="trace-1",
            source_span_id="span-1",
            primary_interactions=3,
        )


def test_experiment_reproducible_checksum_and_result_append_only_shape() -> None:
    experiment = _experiment()
    score = score_from_boolean_results(metric_name="task_success", results=(True, False, True), evaluator=_evaluator(), source="fixture")
    result = ExperimentResult(result_id="result-1", result_version="v1", experiment=experiment, scores=(score,), generated_at=datetime.now(UTC))

    assert experiment.public()["candidate_revision_id"] == "rev-candidate"
    assert experiment.reproducible_checksum == _experiment().reproducible_checksum
    assert result.public()["scores"][0]["sample_count"] == 3
    assert result.public()["content_included"] is False


def test_score_empty_failed_states_are_not_zero_filled_and_sensitive_labels_rejected() -> None:
    empty_score = score_from_boolean_results(metric_name="task_success", results=(), evaluator=_evaluator(), source="fixture")

    assert empty_score.state == ScoreState.EMPTY
    assert empty_score.value is None
    with pytest.raises(ValueError, match="sensitive_label"):
        assert_no_sensitive_metric_labels({"prompt": "raw user prompt"})


def test_annotation_claim_ttl_sod_and_conflict() -> None:
    task = AnnotationTask(task_id="task-1", example=_example(), required_reviewers=2, created_by="maker")

    with pytest.raises(ValueError, match="sod"):
        task.claim(actor="maker", ttl=timedelta(minutes=5), maker="maker")
    task.claim(actor="reviewer-1", ttl=timedelta(minutes=5), maker="maker")
    task.submit_review(actor="reviewer-1", label="pass")
    task.claim(actor="reviewer-2", ttl=timedelta(minutes=5))
    task.submit_review(actor="reviewer-2", label="fail")

    assert task.public()["state"] == "conflict"
    assert task.public()["content_included"] is False


def test_annotation_expired_claim_is_reported_as_expired_not_claimed() -> None:
    task = AnnotationTask(task_id="task-1", example=_example(), required_reviewers=2, created_by="maker")
    task.claim(actor="reviewer-1", ttl=timedelta(minutes=5))

    assert task.public()["state"] == "claimed"
    after_expiry = task.claim_expires_at + timedelta(seconds=1)
    assert task.effective_state(now=after_expiry) == AnnotationState.EXPIRED
    assert task.public(now=after_expiry)["state"] == "expired"


def test_online_monitor_budget_decisions_keep_runtime_closed() -> None:
    budget = OnlineMonitorBudget(
        tenant_id="tenant-1",
        project_id="project-1",
        endpoint_id="endpoint-1",
        revision_id="rev-1",
        daily_token_budget=100,
        monthly_token_budget=1000,
        currency_budget=10.0,
        sampling_cap=0.1,
        degrade_threshold=0.8,
        kill_threshold=1.5,
    )

    assert budget.decide(used_tokens=10, used_currency=1.0, requested_sampling=0.2) == BudgetDecision.DEGRADE
    assert budget.decide(used_tokens=200, used_currency=1.0, requested_sampling=0.05) == BudgetDecision.KILL
    assert ONLINE_EVALUATOR_RUNTIME_ALLOWED is False
    assert PRODUCTION_SAMPLING_ALLOWED is False


def test_online_monitor_monthly_budget_triggers_same_level_stop_and_kill() -> None:
    budget = OnlineMonitorBudget(
        tenant_id="tenant-1",
        project_id="project-1",
        endpoint_id="endpoint-1",
        revision_id="rev-1",
        daily_token_budget=100,
        monthly_token_budget=1000,
        currency_budget=10.0,
        sampling_cap=0.1,
        degrade_threshold=0.8,
        kill_threshold=1.5,
    )

    assert budget.decide(used_tokens=10, used_currency=1.0, requested_sampling=0.05, monthly_used_tokens=850) == BudgetDecision.DEGRADE
    assert budget.decide(used_tokens=10, used_currency=1.0, requested_sampling=0.05, monthly_used_tokens=1200) == BudgetDecision.STOP
    assert budget.decide(used_tokens=10, used_currency=1.0, requested_sampling=0.05, monthly_used_tokens=1600) == BudgetDecision.KILL


def test_release_gate_outputs_decision_input_without_enforcement() -> None:
    score = score_from_boolean_results(metric_name="task_success", results=(True, True), evaluator=_evaluator(), source="fixture")
    evidence = _evidence((score,))

    decision_input = evidence.decision_input()
    assert decision_input["decision"] == "pass_input"
    assert decision_input["decision_reason"] == "all_scores_ok"
    assert decision_input["enforcement_allowed"] is False
    assert RELEASE_GATE_ENFORCEMENT_ALLOWED is False


def test_release_gate_empty_scores_are_no_evidence_not_pass() -> None:
    evidence = _evidence(())

    decision_input = evidence.decision_input()
    assert decision_input["decision"] == "needs_override"
    assert decision_input["decision_reason"] == "no_evidence"
    assert decision_input["threshold_source"] == "default"
    assert decision_input["enforcement_allowed"] is False


def test_release_gate_threshold_comes_from_evaluator_or_explicit_input() -> None:
    evaluator = _evaluator()
    half_score = score_from_boolean_results(metric_name="task_success", results=(True, False), evaluator=evaluator, source="fixture")
    evidence = _evidence((half_score,))

    from_evaluator = evidence.decision_input(evaluator=evaluator)
    assert from_evaluator["decision"] == "fail_input"
    assert from_evaluator["decision_reason"] == "below_threshold"
    assert from_evaluator["threshold"] == evaluator.threshold
    assert from_evaluator["threshold_source"] == "evaluator:eval-rule:v1"

    explicit = evidence.decision_input(threshold=0.4)
    assert explicit["decision"] == "pass_input"
    assert explicit["threshold"] == 0.4
    assert explicit["threshold_source"] == "explicit"


def test_in_memory_repositories_are_scope_bound() -> None:
    dataset_repo = InMemoryDatasetRepository()
    experiment_repo = InMemoryExperimentRepository()
    evaluator_repo = InMemoryEvaluationRepository()
    annotation_repo = InMemoryAnnotationRepository()
    dataset = _dataset()
    experiment = _experiment(dataset)
    task = AnnotationTask(task_id="task-1", example=dataset.examples[0], required_reviewers=1, created_by="maker")

    dataset_repo.put(dataset)
    experiment_repo.put_experiment(experiment)
    evaluator_repo.put_evaluator(_evaluator())
    annotation_repo.put(task)

    assert dataset_repo.get("dataset-1", "v1", scope=_scope()).dataset_id == "dataset-1"
    assert experiment_repo.get_experiment("experiment-1", "v1", scope=_scope()).experiment_id == "experiment-1"
    assert evaluator_repo.get_evaluator("eval-rule", "v1").evaluator_id == "eval-rule"
    assert annotation_repo.get("task-1", scope=_scope()).task_id == "task-1"
    with pytest.raises(Exception):
        dataset_repo.get("dataset-1", "v1", scope=_scope("project-2"))


def test_p24_frontend_and_helpers_keep_closed_flags() -> None:
    datasets_view = (ROOT / "web/apps/web-antd/src/views/superagent/control-v2/views/project/evaluate/DatasetsView.vue").read_text(
        encoding="utf-8"
    )
    experiments_view = (
        ROOT / "web/apps/web-antd/src/views/superagent/control-v2/views/project/evaluate/ExperimentsView.vue"
    ).read_text(encoding="utf-8")
    online_view = (
        ROOT / "web/apps/web-antd/src/views/superagent/control-v2/views/project/evaluate/OnlineEvaluatorsView.vue"
    ).read_text(encoding="utf-8")
    online_helper = (ROOT / "scripts/p24_online_eval_worker.py").read_text(encoding="utf-8")
    gate_helper = (ROOT / "scripts/p24_release_gate_eval.py").read_text(encoding="utf-8")

    assert "annotationWriteEnabled = false" in datasets_view
    assert "productionSamplingAllowed = false" in experiments_view
    assert "onlineJudgeRuntimeAllowed = false" in online_view
    assert "does not call an online judge" in online_helper
    assert "does not enforce Release Gate" in gate_helper
