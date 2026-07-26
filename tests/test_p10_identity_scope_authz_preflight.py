from __future__ import annotations

import scripts.audit_p10_identity_scope_authz as p10


def test_p10_preflight_is_ready_after_p09_signed_approvals() -> None:
    report = p10.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_implementation"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["runtime_module_count"] == report["summary"]["required_runtime_module_count"]
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["blockers"] == []


def test_p10_preflight_text_audit_accepts_explicit_signed_approval_packet() -> None:
    p09_adr = """
| Decision ID | Status |
| --- | --- |
| A-01 | approved_for_implementation |
| A-02 | approved_for_implementation |
| A-04 | approved_for_implementation |
| B-01 claim/capability/step-up | approved_for_implementation |
"""
    p09_sprint = "approved_for_p10_input"
    p10_sprint = "implementation may start after approvals"

    result = p10.audit_preflight_texts(p09_adr, p09_sprint, p10_sprint)

    assert result["preflight_status"] == "ready_for_implementation"
    assert result["implementation_allowed"] is True
    assert result["blockers"] == []


def test_p10_preflight_requires_blocked_doc_controls_when_approvals_are_missing() -> None:
    p09_adr = """
| Decision ID | Status |
| --- | --- |
| A-01 | candidate_not_approved_for_implementation |
| A-02 | candidate_not_approved_for_implementation |
| A-04 | candidate_not_approved_for_implementation |
| B-01 claim/capability/step-up | blocked_pending_iam_security_spike |
"""
    p09_sprint = "实现完成 / 待 Owner 签署"
    p10_sprint = "P10 placeholder without stop lines"

    result = p10.audit_preflight_texts(p09_adr, p09_sprint, p10_sprint)

    assert result["preflight_status"] == "blocked_missing_approval"
    assert result["implementation_allowed"] is False
    assert any("preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
