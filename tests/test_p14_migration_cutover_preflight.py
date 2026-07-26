from __future__ import annotations

import scripts.audit_p14_migration_cutover as p14


def _ready_report() -> dict[str, object]:
    return {
        "summary": {
            "implementation_allowed": True,
            "preflight_status": "ready_for_implementation",
        }
    }


def test_p14_preflight_is_ready_after_p11_p12_p13_b07_and_migration_adr_are_ready() -> None:
    report = p14.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_implementation"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["runtime_module_count"] == report["summary"]["required_runtime_module_count"]
    assert report["summary"]["p11_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p12_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p13_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["b07_status"] == "approved_for_implementation"
    assert report["blockers"] == []


def test_p14_preflight_text_accepts_ready_dependencies_b07_and_migration_adr() -> None:
    p09_adr = """
| Decision ID | Status |
| --- | --- |
| B-07 retention | approved_for_implementation |
"""
    p14_sprint = "MIGRATION_ADR_APPROVED_FOR_IMPLEMENTATION"

    result = p14.audit_preflight_texts(
        p14_sprint,
        p09_adr,
        _ready_report(),
        _ready_report(),
        _ready_report(),
    )

    assert result["preflight_status"] == "ready_for_implementation"
    assert result["implementation_allowed"] is True
    assert result["blockers"] == []
    assert result["b07_status"] == "approved_for_implementation"


def test_p14_preflight_requires_blocked_migration_terms_when_dependencies_missing() -> None:
    blocked = {
        "summary": {
            "implementation_allowed": False,
            "preflight_status": "blocked",
        }
    }
    p09_adr = """
| Decision ID | Status |
| --- | --- |
| B-07 retention | blocked_pending_compliance_data_policy |
"""

    result = p14.audit_preflight_texts(
        "placeholder without migration stop lines",
        p09_adr,
        blocked,
        blocked,
        blocked,
    )

    assert result["preflight_status"] == "blocked_missing_dependencies"
    assert result["implementation_allowed"] is False
    assert any("preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
    assert any("object-family term" in error for error in result["errors"])
    assert any("migration/reconciliation term" in error for error in result["errors"])
