from __future__ import annotations

import scripts.audit_p13_registry_identity as p13


def _ready_report() -> dict[str, object]:
    return {
        "summary": {
            "implementation_allowed": True,
            "preflight_status": "ready_for_implementation",
        }
    }


def test_p13_preflight_is_ready_after_p10_p11_p12_and_object_adr_are_ready() -> None:
    report = p13.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_implementation"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["runtime_module_count"] == report["summary"]["required_runtime_module_count"]
    assert report["summary"]["p10_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p11_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p12_preflight_status"] == "ready_for_implementation"
    assert report["blockers"] == []


def test_p13_preflight_text_accepts_ready_dependencies_and_object_adr() -> None:
    text = "OBJECT_ADR_APPROVED_FOR_IMPLEMENTATION"

    result = p13.audit_preflight_text(text, _ready_report(), _ready_report(), _ready_report())

    assert result["preflight_status"] == "ready_for_implementation"
    assert result["implementation_allowed"] is True
    assert result["blockers"] == []


def test_p13_preflight_requires_blocked_registry_terms_when_dependencies_missing() -> None:
    blocked = {
        "summary": {
            "implementation_allowed": False,
            "preflight_status": "blocked",
        }
    }

    result = p13.audit_preflight_text("placeholder without registry stop lines", blocked, blocked, blocked)

    assert result["preflight_status"] == "blocked_missing_dependencies"
    assert result["implementation_allowed"] is False
    assert any("preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
    assert any("schema/object term" in error for error in result["errors"])
    assert any("mapping/import-preview term" in error for error in result["errors"])
    assert any("compatibility term" in error for error in result["errors"])
