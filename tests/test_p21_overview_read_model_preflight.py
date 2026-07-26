from __future__ import annotations

import scripts.audit_p21_overview_read_model as p21


def _ready_report(status: str = "ready_for_implementation") -> dict[str, object]:
    return {
        "summary": {
            "implementation_allowed": True,
            "preflight_status": status,
            "ok": True,
        }
    }


def _blocked_report(status: str) -> dict[str, object]:
    return {
        "summary": {
            "implementation_allowed": False,
            "preflight_status": status,
            "ok": True,
        }
    }


def _static_safety(ok: bool = True) -> dict[str, object]:
    return {
        "usage_get_readonly": ok,
        "overview_fanout_present": ok,
        "overview_read_model_flag_wired": False,
        "static_safe": ok,
    }


def _complete_blocked_text() -> tuple[str, str]:
    sprint = """
P21 preflight blocked
Do not create or wire Project/Agent Overview Read Model runtime.
Do not switch `control_v2_overview_read_model` on by default.
Do not perform GET ingest or scan 5,000 events.
Do not connect a data source without canonical scope/window/watermark.
Do not fill missing/no telemetry/unsupported/forbidden/stale/partial with zero.
Do not hide shadow diff in the frontend.
Do not let Project Overview implicitly select one Agent.
Do not use cache keys that omit subject, capability version, scope, selector, window or contract.
Do not put tenant/PII/high-cardinality values in metric labels.
P20 rollup/storage
P16 Overview/Portfolio additive contract
`control_v2_overview_read_model`
old compatibility summary
shadow
Project/Agent scope separation
5,000 event scan = 0
missing-vs-zero
P22/P23/P27
"""
    adr = """
ProjectOverviewReadModel
AgentOverviewReadModel
canonical `resource_scope`
version_selector
requested_window
timezone
generated_at
contract_version
request_id
trace_id
value unit state as_of coverage sample_count denominator evaluator_version source watermark drilldown
partial unsupported no_telemetry forbidden stale integrity_error
risks todos incidents dependency_health
source_errors
limit
has_more
bounded Top-N
GET ingest = 0
5,000 event scan = 0
ETag
If-None-Match
stampede protection
subject
capability version
shadow
missing-vs-zero
Automatic stop
"""
    return sprint, adr


def test_p21_preflight_is_ready_after_p20_p16_and_approvals_are_ready() -> None:
    report = p21.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_overview_read_model_implementation"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["read_model_runtime_allowed"] is True
    assert report["summary"]["shadow_allowed"] is True
    assert report["summary"]["production_switch_allowed"] is False
    assert report["summary"]["runtime_file_count"] == 3
    assert report["summary"]["proof_file_count"] == 3
    assert report["summary"]["required_proof_file_count"] == 3
    assert report["summary"]["p20_preflight_status"] == "ready_for_rollup_backup_preparation"
    assert report["summary"]["p16_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["usage_get_readonly"] is True
    assert report["summary"]["overview_fanout_present"] is True
    assert report["summary"]["overview_read_model_flag_wired"] is False
    assert report["blockers"] == []


def test_p21_text_accepts_ready_dependencies_and_signed_markers() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P21_PROJECT_AGENT_OVERVIEW_CONTRACT_APPROVED owner=Product/Architecture/Backend/Frontend
APPROVAL_CONFIRMED::P21_SOURCE_WINDOW_TIMEOUT_POLICY_APPROVED owner=Data/SRE/Security
APPROVAL_CONFIRMED::P21_CACHE_SHADOW_POLICY_APPROVED owner=SRE/QA/Data
APPROVAL_CONFIRMED::P21_FRONTEND_FLAG_ROLLBACK_APPROVED owner=Frontend/Product/SRE
APPROVAL_CONFIRMED::P21_PERFORMANCE_BUDGET_APPROVED owner=SRE/QA
"""

    result = p21.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _ready_report("ready_for_rollup_backup_preparation"),
        _ready_report("ready_for_implementation"),
        _static_safety(),
    )

    assert result["preflight_status"] == "ready_for_overview_read_model_implementation"
    assert result["implementation_allowed"] is True
    assert result["read_model_runtime_allowed"] is True
    assert result["shadow_allowed"] is True
    assert result["production_switch_allowed"] is False
    assert result["blockers"] == []


def test_p21_production_switch_marker_is_not_allowed() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P21_PROJECT_AGENT_OVERVIEW_CONTRACT_APPROVED owner=Product/Architecture/Backend/Frontend
APPROVAL_CONFIRMED::P21_SOURCE_WINDOW_TIMEOUT_POLICY_APPROVED owner=Data/SRE/Security
APPROVAL_CONFIRMED::P21_CACHE_SHADOW_POLICY_APPROVED owner=SRE/QA/Data
APPROVAL_CONFIRMED::P21_FRONTEND_FLAG_ROLLBACK_APPROVED owner=Frontend/Product/SRE
APPROVAL_CONFIRMED::P21_PERFORMANCE_BUDGET_APPROVED owner=SRE/QA
APPROVAL_CONFIRMED::P21_PRODUCTION_READ_MODEL_SWITCH_APPROVED owner=Product/SRE/Security
"""

    result = p21.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _ready_report("ready_for_rollup_backup_preparation"),
        _ready_report("ready_for_implementation"),
        _static_safety(),
    )

    assert result["production_switch_allowed"] is False
    assert any("must not approve production read-model switch" in error for error in result["errors"])


def test_p21_preflight_requires_terms_when_dependencies_missing() -> None:
    result = p21.audit_preflight_texts(
        "placeholder",
        "placeholder",
        _blocked_report("p20_blocked"),
        _blocked_report("p16_blocked"),
        _static_safety(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert any("P21 preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
    assert any("ADR missing terms" in error for error in result["errors"])
    assert any("sprint doc missing terms" in error for error in result["errors"])


def test_p21_static_safety_failure_blocks_check() -> None:
    result = p21.audit_preflight_texts(
        *_complete_blocked_text(),
        _blocked_report("p20_blocked"),
        _blocked_report("p16_blocked"),
        _static_safety(ok=False),
    )

    assert any("P21 static safety failed" in error for error in result["errors"])


def test_p21_blocked_docs_are_sufficient_for_consistent_fail_closed_state() -> None:
    result = p21.audit_preflight_texts(
        *_complete_blocked_text(),
        _blocked_report("p20_blocked"),
        _blocked_report("p16_blocked"),
        _static_safety(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert result["errors"] == []
