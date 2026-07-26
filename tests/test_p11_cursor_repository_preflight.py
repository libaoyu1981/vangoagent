from __future__ import annotations

import scripts.audit_p11_cursor_repository as p11


def test_p11_preflight_requires_core_modules_after_p10_contract_is_ready() -> None:
    report = p11.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_implementation"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["runtime_module_count"] == report["summary"]["required_runtime_module_count"]
    assert report["summary"]["p10_preflight_status"] == "ready_for_implementation"
    assert report["blockers"] == []


def test_p11_preflight_text_accepts_ready_p10() -> None:
    p10_report = {
        "summary": {
            "implementation_allowed": True,
            "preflight_status": "ready_for_implementation",
        }
    }

    result = p11.audit_preflight_text("P11 implementation may start", p10_report)

    assert result["preflight_status"] == "ready_for_implementation"
    assert result["implementation_allowed"] is True
    assert result["blockers"] == []


def test_p11_preflight_requires_blocked_contract_terms_when_p10_is_not_ready() -> None:
    p10_report = {
        "summary": {
            "implementation_allowed": False,
            "preflight_status": "blocked_missing_approval",
        }
    }

    result = p11.audit_preflight_text("placeholder without cursor/repository stop lines", p10_report)

    assert result["preflight_status"] == "blocked_by_p10"
    assert result["implementation_allowed"] is False
    assert any("blocked preflight term" in error for error in result["errors"])
    assert any("candidate contract term" in error for error in result["errors"])
    assert any("domain coverage term" in error for error in result["errors"])
