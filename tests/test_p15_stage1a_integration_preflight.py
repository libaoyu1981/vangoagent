from __future__ import annotations

import scripts.audit_p15_stage1a_integration as p15


def _ready_report() -> dict[str, object]:
    return {
        "summary": {
            "implementation_allowed": True,
            "preflight_status": "ready_for_implementation",
        }
    }


def test_p15_preflight_is_ready_after_p10_through_p14_and_policy_are_ready() -> None:
    report = p15.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_implementation"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["runtime_module_count"] == report["summary"]["required_runtime_module_count"]
    assert report["summary"]["p10_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p11_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p12_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p13_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p14_preflight_status"] == "ready_for_implementation"
    assert report["blockers"] == []


def test_p15_preflight_text_accepts_ready_dependencies_and_policy_markers() -> None:
    text = "STAGE1A_INTEGRATION_ENV_FROZEN DEPENDENCY_FACTS_POLICY_APPROVED"

    result = p15.audit_preflight_text(
        text,
        _ready_report(),
        _ready_report(),
        _ready_report(),
        _ready_report(),
        _ready_report(),
    )

    assert result["preflight_status"] == "ready_for_implementation"
    assert result["implementation_allowed"] is True
    assert result["blockers"] == []


def test_p15_preflight_requires_blocked_integration_terms_when_dependencies_missing() -> None:
    blocked = {
        "summary": {
            "implementation_allowed": False,
            "preflight_status": "blocked",
        }
    }

    result = p15.audit_preflight_text(
        "placeholder without stage1a integration stop lines",
        blocked,
        blocked,
        blocked,
        blocked,
        blocked,
    )

    assert result["preflight_status"] == "blocked_missing_stage1a_evidence"
    assert result["implementation_allowed"] is False
    assert any("preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
    assert any("integration matrix term" in error for error in result["errors"])
    assert any("contract path/client term" in error for error in result["errors"])
    assert any("dependency facts term" in error for error in result["errors"])
    assert any("support matrix term" in error for error in result["errors"])
