from __future__ import annotations

import scripts.audit_p22_trace_query_workbench as p22


def _ready_report(status: str = "ready_for_implementation") -> dict[str, object]:
    return {"summary": {"implementation_allowed": True, "preflight_status": status, "ok": True}}


def _blocked_report(status: str) -> dict[str, object]:
    return {"summary": {"implementation_allowed": False, "preflight_status": status, "ok": True}}


def _static_safety(ok: bool = True, *, flag_wired: bool = False) -> dict[str, object]:
    return {
        "p05_static_ok": ok,
        "legacy_run_event_debt": True,
        "existing_runs_adapter_present": ok,
        "trace_query_flag_wired": flag_wired,
        "static_safe": ok,
    }


def _complete_blocked_text() -> tuple[str, str]:
    sprint = """
P22 preflight blocked
Do not create or wire Session/Run/Trace/Span query runtime.
Do not switch `control_v2_trace_query` on by default.
Do not present legacy run_events as complete Trace without mapping reconciliation.
Do not infer retry/resume/handoff/DAG links from ID prefix or timestamp.
Do not return all spans or payload bodies in one response.
Do not mix realtime tail and historical query budgets.
Do not read raw content before P05/P11 authorization and R1 reveal controls.
Do not put raw content, prompt, response, tool args, RAG chunk, IM message, secret, PII or internal path in URL/log/telemetry/persistent cache.
Do not create Dataset rows in P22; Dataset write remains P24.
Do not allow Playground external send by default.
control_v2_trace_query
legacy adapter/quarantine
P05 static evidence
P11 cursor
P14 ID mapping
P18/P19/P20 telemetry chain
P21 Overview/read-model context
1k spans
Dataset write remains P24
Playground no external send
"""
    adr = """
SessionQuery
RunQuery
TraceQuery
SpanQuery
execution_context_type
tenant project environment agent revision endpoint
time window
coverage
legacy mapping
ID map
legacy adapter/quarantine
parent trace
child trace
link trace
retry resume handoff
DAG cycle
P11 cursor
server filter/sort/saved view
Deep links
raw content
segmented
DAG summary segment
waterfall segment
span page segment
span detail segment
1k spans
virtualization
Tail requirements
History requirements
backpressure
jitter/backoff
R1 capability
TTL
read audit
Add to Dataset
P24
Playground
external send disabled
query p95
rows/chunks/cache
"""
    return sprint, adr


def test_p22_repo_preflight_uses_roadmap_sequence_admission() -> None:
    report = p22.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["admission_policy"] == "roadmap_sequence"
    assert report["summary"]["required_signed_marker_count"] == 0
    assert report["summary"]["contract_topic_count"] == 6
    assert report["summary"]["raw_reveal_allowed"] is False
    assert report["summary"]["dataset_write_allowed"] is False
    assert report["summary"]["playground_external_send_allowed"] is False
    assert report["summary"]["production_switch_allowed"] is False
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["runtime_file_count"] == 8
    assert report["summary"]["proof_file_count"] == 8
    assert report["summary"]["required_proof_file_count"] == 8
    assert report["summary"]["p05_static_ok"] is True
    assert report["summary"]["legacy_run_event_debt"] is True
    assert report["summary"]["existing_runs_adapter_present"] is True
    assert report["summary"]["trace_query_flag_wired"] is False


def test_p22_text_accepts_ready_dependencies_without_per_topic_signed_markers() -> None:
    sprint, adr = _complete_blocked_text()

    result = p22.audit_preflight_texts(
        sprint,
        adr,
        _ready_report(),
        _ready_report(),
        _ready_report(),
        _ready_report("ready_for_isolated_emitter_implementation"),
        _ready_report("ready_for_consumer_implementation"),
        _ready_report("ready_for_rollup_backup_preparation"),
        _ready_report("ready_for_overview_read_model_implementation"),
        _static_safety(),
    )

    assert result["preflight_status"] == "ready_for_trace_query_implementation"
    assert result["implementation_allowed"] is True
    assert result["admission_policy"] == "roadmap_sequence"
    assert result["trace_query_runtime_allowed"] is True
    assert result["tail_allowed"] is True
    assert result["raw_reveal_allowed"] is False
    assert result["dataset_write_allowed"] is False
    assert result["playground_external_send_allowed"] is False
    assert result["production_switch_allowed"] is False
    assert result["blockers"] == []


def test_p22_invalid_production_raw_dataset_playground_markers_are_not_allowed() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P22_PRODUCTION_TRACE_QUERY_SWITCH_APPROVED owner=Product/SRE/Security
APPROVAL_CONFIRMED::P22_RAW_CONTENT_REVEAL_APPROVED owner=Security/Compliance
APPROVAL_CONFIRMED::P22_DATASET_WRITE_APPROVED owner=Product/Data
APPROVAL_CONFIRMED::P22_PLAYGROUND_EXTERNAL_SEND_APPROVED owner=Security/SRE
"""

    result = p22.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _ready_report(),
        _ready_report(),
        _ready_report(),
        _ready_report(),
        _ready_report(),
        _ready_report(),
        _ready_report(),
        _static_safety(),
    )

    assert result["production_switch_allowed"] is False
    assert result["raw_reveal_allowed"] is False
    assert result["dataset_write_allowed"] is False
    assert result["playground_external_send_allowed"] is False
    assert any("production trace query switch" in error for error in result["errors"])
    assert any("raw content reveal" in error for error in result["errors"])
    assert any("Dataset write" in error for error in result["errors"])
    assert any("Playground external send" in error for error in result["errors"])


def test_p22_preflight_requires_terms_when_dependencies_missing() -> None:
    result = p22.audit_preflight_texts(
        "placeholder",
        "placeholder",
        _blocked_report("p11_blocked"),
        _blocked_report("p14_blocked"),
        _blocked_report("p16_blocked"),
        _blocked_report("p18_blocked"),
        _blocked_report("p19_blocked"),
        _blocked_report("p20_blocked"),
        _blocked_report("p21_blocked"),
        _static_safety(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert any("P22 preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
    assert any("ADR missing terms" in error for error in result["errors"])
    assert any("sprint doc missing terms" in error for error in result["errors"])


def test_p22_static_safety_failure_blocks_check() -> None:
    result = p22.audit_preflight_texts(
        *_complete_blocked_text(),
        _blocked_report("p11_blocked"),
        _blocked_report("p14_blocked"),
        _blocked_report("p16_blocked"),
        _blocked_report("p18_blocked"),
        _blocked_report("p19_blocked"),
        _blocked_report("p20_blocked"),
        _blocked_report("p21_blocked"),
        _static_safety(ok=False),
    )

    assert any("P22 static safety failed" in error for error in result["errors"])


def test_p22_trace_query_flag_wired_while_blocked_is_error() -> None:
    result = p22.audit_preflight_texts(
        *_complete_blocked_text(),
        _blocked_report("p11_blocked"),
        _blocked_report("p14_blocked"),
        _blocked_report("p16_blocked"),
        _blocked_report("p18_blocked"),
        _blocked_report("p19_blocked"),
        _blocked_report("p20_blocked"),
        _blocked_report("p21_blocked"),
        _static_safety(flag_wired=True),
    )

    assert any("control_v2_trace_query appears wired" in error for error in result["errors"])


def test_p22_blocked_docs_are_sufficient_for_consistent_fail_closed_state() -> None:
    result = p22.audit_preflight_texts(
        *_complete_blocked_text(),
        _blocked_report("p11_blocked"),
        _blocked_report("p14_blocked"),
        _blocked_report("p16_blocked"),
        _blocked_report("p18_blocked"),
        _blocked_report("p19_blocked"),
        _blocked_report("p20_blocked"),
        _blocked_report("p21_blocked"),
        _static_safety(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert result["errors"] == []
