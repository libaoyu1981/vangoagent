from __future__ import annotations

import scripts.audit_p12_operation_outbox as p12


def test_p12_preflight_is_ready_after_p10_p11_and_b06_are_approved() -> None:
    report = p12.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_implementation"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["runtime_module_count"] == report["summary"]["required_runtime_module_count"]
    assert report["summary"]["p10_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p11_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["b06_status"] == "approved_for_implementation"
    assert report["blockers"] == []


def test_p12_preflight_text_accepts_ready_p10_and_b06() -> None:
    p10_report = {
        "summary": {
            "implementation_allowed": True,
            "preflight_status": "ready_for_implementation",
        }
    }
    p09_adr = """
| Decision ID | Status |
| --- | --- |
| B-06 KMS/WORM 实现 | approved_for_implementation |
"""

    result = p12.audit_preflight_texts("P12 implementation may start", p09_adr, p10_report)

    assert result["preflight_status"] == "ready_for_implementation"
    assert result["implementation_allowed"] is True
    assert result["blockers"] == []
    assert result["b06_status"] == "approved_for_implementation"


def test_p12_preflight_requires_blocked_adr_terms_when_dependencies_are_missing() -> None:
    p10_report = {
        "summary": {
            "implementation_allowed": False,
            "preflight_status": "blocked_missing_approval",
        }
    }
    p09_adr = """
| Decision ID | Status |
| --- | --- |
| B-06 KMS/WORM 实现 | blocked_pending_security_sre_compliance_adr |
"""

    result = p12.audit_preflight_texts("placeholder without operation stop lines", p09_adr, p10_report)

    assert result["preflight_status"] == "blocked_missing_p10_or_b06"
    assert result["implementation_allowed"] is False
    assert any("preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
    assert any("operation state term" in error for error in result["errors"])
    assert any("idempotency term" in error for error in result["errors"])
    assert any("contract term" in error for error in result["errors"])
