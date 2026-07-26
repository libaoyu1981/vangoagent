from __future__ import annotations

import scripts.audit_p24_evaluation_models as p24


def _ready_report(status: str = "ready_for_implementation") -> dict[str, object]:
    return {"summary": {"implementation_allowed": True, "preflight_status": status, "ok": True}}


def _blocked_report(status: str) -> dict[str, object]:
    return {"summary": {"implementation_allowed": False, "preflight_status": status, "ok": True}}


def _static_safety(ok: bool = True, *, runtime_wired: bool = False) -> dict[str, object]:
    return {
        "legacy_rag_eval_present": ok,
        "legacy_rag_eval_route_present": ok,
        "evidence_module_present": ok,
        "evaluation_runtime_wired": runtime_wired,
        "static_safe": ok,
    }


def _dependency_reports(ready: bool = False) -> dict[str, dict[str, object]]:
    if ready:
        return {key: _ready_report(f"{key}_ready") for key in ("p13", "p18", "p19", "p20", "p21", "p22", "p23")}
    return {
        "p13": _blocked_report("blocked_missing_dependencies"),
        "p18": _blocked_report("blocked_schema_spike_only"),
        "p19": _blocked_report("blocked_preflight_only"),
        "p20": _blocked_report("blocked_preflight_only"),
        "p21": _blocked_report("blocked_preflight_only"),
        "p22": _blocked_report("blocked_preflight_only"),
        "p23": _blocked_report("blocked_preflight_only"),
    }


def _complete_blocked_text() -> tuple[str, str]:
    sprint = """
P24 preflight blocked
Do not create or wire CPv2 Dataset/Experiment/Evaluator runtime while prerequisites are blocked.
Do not enable online evaluator, online judge, production sampling or monitor writes.
Do not enforce Release Gate or trigger deployment from P24.
Do not create Annotation Queue write/claim runtime while blocked.
Do not copy prompt/response/tool args/RAG chunk/IM/PII/secret/internal path into metrics, logs, URLs or uncontrolled stores.
Do not display no samples/no permission/failure as 0.
Do not add bad Trace to Dataset without P22 scope-safe trace context, P05 reveal controls, capability and audit.
Do not store content body outside controlled content_ref with classification/retention/consent.
Do not import retired external Eval assets without checksum/reconciliation and controlled content boundary.
Do not wire P26 release/deployment consumption from P24.
P13 Agent/Revision identity
P18 Telemetry
P19 UsageFact
P20 Rollup
P21 Read Model
P22 Trace Workbench
P23 Alert/Incident
B-04 Evaluation owner/on-call/budget/retention
Dataset/Experiment core
Evaluator/Annotation
Online Monitor/Release Gate
online evaluator default off
no samples/no permission/failure
bad Trace to Dataset <=2 primary interactions
P26
"""
    adr = """
Dataset
Example
stable ID
version
provenance
source Trace
Incident
manual
import
scope
classification
digest
content_ref
consent
retention
capability
audit
Experiment
candidate Revision
baseline Revision
dataset version
evaluator versions
runtime/environment snapshot
seed
config
checksum
reproducible
code evaluator
rule evaluator
LLM-as-judge
human evaluator
input policy
output schema
threshold
cost
task success
tool selection
argument correctness
groundedness
citation
no-answer
safety
latency
sample_count
denominator
coverage
confidence interval
Annotation Queue
claim
TTL
pairwise
conflict
SoD
Online Monitor
endpoint
revision
daily/monthly token budget
currency budget
sampling cap
degrade
kill policy
Release Gate
evidence
decision input
override
reason
ticket
"""
    return sprint, adr


def test_p24_preflight_is_ready_after_dependencies_and_approvals_are_ready() -> None:
    report = p24.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_evaluation_model_implementation"
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["dataset_core_allowed"] is True
    assert report["summary"]["experiment_core_allowed"] is True
    assert report["summary"]["evaluator_model_allowed"] is True
    assert report["summary"]["annotation_write_allowed"] is True
    assert report["summary"]["online_monitor_model_allowed"] is True
    assert report["summary"]["online_evaluator_runtime_allowed"] is False
    assert report["summary"]["production_sampling_allowed"] is False
    assert report["summary"]["release_gate_enforcement_allowed"] is False
    assert report["summary"]["runtime_file_count"] == 10
    assert report["summary"]["proof_file_count"] == 10
    assert report["summary"]["required_proof_file_count"] == 10
    assert report["summary"]["p13_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p18_preflight_status"] == "ready_for_isolated_emitter_implementation"
    assert report["summary"]["p19_preflight_status"] == "ready_for_consumer_implementation"
    assert report["summary"]["p20_preflight_status"] == "ready_for_rollup_backup_preparation"
    assert report["summary"]["p21_preflight_status"] == "ready_for_overview_read_model_implementation"
    assert report["summary"]["p22_preflight_status"] == "ready_for_trace_query_implementation"
    assert report["summary"]["p23_preflight_status"] == "ready_for_alert_incident_implementation"
    assert report["summary"]["legacy_rag_eval_present"] is True
    assert report["summary"]["legacy_rag_eval_route_present"] is True
    assert report["summary"]["evidence_module_present"] is True
    assert report["summary"]["evaluation_runtime_wired"] is False
    assert report["blockers"] == []


def test_p24_text_accepts_ready_dependencies_and_signed_markers() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P24_B04_EVALUATION_OWNER_ONCALL_BUDGET_RETENTION_APPROVED owner=Product/SRE/Data/Compliance
APPROVAL_CONFIRMED::P24_EVALUATION_ADR_APPROVED owner=Architecture/Security/Product
APPROVAL_CONFIRMED::P24_DATASET_PROVENANCE_POLICY_APPROVED owner=Security/Data/Backend
APPROVAL_CONFIRMED::P24_EVALUATOR_VERSION_SCORE_POLICY_APPROVED owner=Product/Data/QA
APPROVAL_CONFIRMED::P24_ANNOTATION_QUEUE_POLICY_APPROVED owner=Product/Security/QA
APPROVAL_CONFIRMED::P24_ONLINE_MONITOR_BUDGET_POLICY_APPROVED owner=SRE/Data/Finance
APPROVAL_CONFIRMED::P24_RELEASE_GATE_CONTRACT_APPROVED owner=Architecture/SRE/Product
"""

    result = p24.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _dependency_reports(ready=True),
        _static_safety(),
    )

    assert result["preflight_status"] == "ready_for_evaluation_model_implementation"
    assert result["implementation_allowed"] is True
    assert result["dataset_core_allowed"] is True
    assert result["experiment_core_allowed"] is True
    assert result["evaluator_model_allowed"] is True
    assert result["annotation_write_allowed"] is True
    assert result["online_monitor_model_allowed"] is True
    assert result["online_evaluator_runtime_allowed"] is False
    assert result["production_sampling_allowed"] is False
    assert result["release_gate_enforcement_allowed"] is False
    assert result["blockers"] == []


def test_p24_invalid_online_judge_sampling_and_gate_markers_are_not_allowed() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P24_B04_EVALUATION_OWNER_ONCALL_BUDGET_RETENTION_APPROVED owner=Product/SRE/Data/Compliance
APPROVAL_CONFIRMED::P24_EVALUATION_ADR_APPROVED owner=Architecture/Security/Product
APPROVAL_CONFIRMED::P24_DATASET_PROVENANCE_POLICY_APPROVED owner=Security/Data/Backend
APPROVAL_CONFIRMED::P24_EVALUATOR_VERSION_SCORE_POLICY_APPROVED owner=Product/Data/QA
APPROVAL_CONFIRMED::P24_ANNOTATION_QUEUE_POLICY_APPROVED owner=Product/Security/QA
APPROVAL_CONFIRMED::P24_ONLINE_MONITOR_BUDGET_POLICY_APPROVED owner=SRE/Data/Finance
APPROVAL_CONFIRMED::P24_RELEASE_GATE_CONTRACT_APPROVED owner=Architecture/SRE/Product
APPROVAL_CONFIRMED::P24_ONLINE_JUDGE_ENABLE_APPROVED owner=SRE/Data
APPROVAL_CONFIRMED::P24_RELEASE_GATE_ENFORCEMENT_APPROVED owner=SRE/Product
APPROVAL_CONFIRMED::P24_PRODUCTION_SAMPLING_APPROVED owner=SRE/Data
"""

    result = p24.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _dependency_reports(ready=True),
        _static_safety(),
    )

    assert result["online_evaluator_runtime_allowed"] is False
    assert result["production_sampling_allowed"] is False
    assert result["release_gate_enforcement_allowed"] is False
    assert any("online judge" in error for error in result["errors"])
    assert any("Release Gate enforcement" in error for error in result["errors"])
    assert any("production sampling" in error for error in result["errors"])


def test_p24_preflight_requires_terms_when_dependencies_missing() -> None:
    result = p24.audit_preflight_texts(
        "placeholder",
        "placeholder",
        _dependency_reports(),
        _static_safety(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert any("P24 preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
    assert any("ADR missing terms" in error for error in result["errors"])
    assert any("sprint doc missing terms" in error for error in result["errors"])


def test_p24_static_safety_failure_blocks_check() -> None:
    result = p24.audit_preflight_texts(
        *_complete_blocked_text(),
        _dependency_reports(),
        _static_safety(ok=False),
    )

    assert any("P24 static safety failed" in error for error in result["errors"])


def test_p24_runtime_wired_while_blocked_is_error() -> None:
    result = p24.audit_preflight_texts(
        *_complete_blocked_text(),
        _dependency_reports(),
        _static_safety(runtime_wired=True),
    )

    assert any("P24 Evaluation runtime appears wired" in error for error in result["errors"])


def test_p24_blocked_docs_are_sufficient_for_consistent_fail_closed_state() -> None:
    result = p24.audit_preflight_texts(
        *_complete_blocked_text(),
        _dependency_reports(),
        _static_safety(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert result["errors"] == []
