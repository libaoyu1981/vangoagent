from __future__ import annotations

import scripts.audit_p16_workspace_portfolio as p16


def _ready_report() -> dict[str, object]:
    return {
        "summary": {
            "implementation_allowed": True,
            "preflight_status": "ready_for_implementation",
            "ok": True,
        }
    }


def test_p16_preflight_is_ready_after_p15_registry_and_build_approval() -> None:
    report = p16.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_implementation"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["runtime_file_count"] == report["summary"]["required_runtime_file_count"]
    assert report["summary"]["p03_ok"] is True
    assert report["summary"]["p15_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p13_preflight_status"] == "ready_for_implementation"
    assert report["blockers"] == []


def test_p16_preflight_text_accepts_ready_dependencies_and_build_marker() -> None:
    text = "P16_WORKSPACE_PORTFOLIO_BUILD_APPROVED"
    p03_report = {"summary": {"ok": True}}

    result = p16.audit_preflight_text(text, p03_report, _ready_report(), _ready_report())

    assert result["preflight_status"] == "ready_for_implementation"
    assert result["implementation_allowed"] is True
    assert result["blockers"] == []


def test_p16_preflight_requires_blocked_workspace_terms_when_dependencies_missing() -> None:
    p03_report = {"summary": {"ok": False}}
    blocked = {
        "summary": {
            "implementation_allowed": False,
            "preflight_status": "blocked",
        }
    }

    result = p16.audit_preflight_text(
        "placeholder without workspace portfolio stop lines",
        p03_report,
        blocked,
        blocked,
    )

    assert result["preflight_status"] == "blocked_missing_stage1a_or_registry"
    assert result["implementation_allowed"] is False
    assert any("preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
    assert any("page/route/API/flag term" in error for error in result["errors"])
    assert any("state matrix term" in error for error in result["errors"])
    assert any("legacy mapping term" in error for error in result["errors"])
    assert any("P17 boundary term" in error for error in result["errors"])
