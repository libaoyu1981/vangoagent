from __future__ import annotations

import scripts.audit_p17_pilot as p17


def _ready_report(**summary: object) -> dict[str, object]:
    base = {
        "implementation_allowed": True,
        "preflight_status": "ready_for_implementation",
        "ok": True,
    }
    base.update(summary)
    return {"summary": base}


def _blocked_report(status: str = "blocked") -> dict[str, object]:
    return {
        "summary": {
            "implementation_allowed": False,
            "preflight_status": status,
            "ok": True,
        }
    }


def _complete_blocked_doc_text() -> str:
    return """
preflight blocked
Do not enable `control_v2_enabled` for production users, tenant, project or cohort.
Do not run production synthetic checks or RUM collection.
Do not create production shadow diff traffic.
Do not open any read/write action beyond its Per-action Gate.
Do not relax tenant/project/environment isolation for single-project `biao`.
Do not collect prompt/content/body/PII in exposure, shadow, RUM or trace evidence.
pilot project `biao`
observation window
cohort layers
on-call owner
privacy review
rollback owner
tenant/project/user default off
frontend version backend version feature flag version route ID session ID request ID trace ID no content/body capture
Shadow diff scope state `as_of` missing is not zero stable order `allowed_actions` extra QPS/storage/write amplification automatic stop
LCP INP CLS route-ready bundle/chunk size critical request count API p95/error/cancel/cache console/route error coverage/freshness cold vs warm cache
cross-scope diff integrity error raw exposure forbidden action success disable cohort flag clear incompatible cache legacy hardened read-only path
flag disable legacy redirect rollback network deny adapter/primary rollback user communication RUM evidence retention 30 seconds
"""


def test_p17_preflight_is_ready_after_pilot_dependencies_are_signed() -> None:
    report = p17.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_pilot_execution"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["runtime_file_count"] == 1
    assert report["summary"]["proof_file_count"] == report["summary"]["required_proof_file_count"]
    assert report["summary"]["p16_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p08_pilot_ready"] == "conditional_owner_review_required"
    assert report["summary"]["p02_stage_b_ready"] is True
    assert report["summary"]["p15_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p13_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p14_preflight_status"] == "ready_for_implementation"
    assert report["blockers"] == []


def test_p17_preflight_text_accepts_ready_dependencies_and_signed_markers() -> None:
    text = (
        "Signed marker: P08_PILOT_READY_OWNER_REVIEW_APPROVED\n"
        "Signed marker: BIAO_COHORT_APPROVED_FOR_PILOT\n"
        "Signed marker: P17_PRODUCTION_CHANGE_WINDOW_APPROVED\n"
        "Signed marker: P17_FLAG_MONITORING_ROLLBACK_APPROVED\n"
        "Signed marker: P17_DATA_PROTECTION_PRIVACY_APPROVED\n"
    )

    result = p17.audit_preflight_text(
        text,
        _ready_report(),
        _ready_report(pilot_ready="pilot_ready_signed"),
        {"summary": {"stage_b_ready": True}},
        _ready_report(),
        _ready_report(),
        _ready_report(),
    )

    assert result["preflight_status"] == "ready_for_pilot_execution"
    assert result["implementation_allowed"] is True
    assert result["blockers"] == []


def test_p17_signoff_packet_contains_only_explicit_signed_markers_after_approval() -> None:
    packet = p17.P17_SIGNOFF_PACKET.read_text(encoding="utf-8")

    assert "BIAO_COHORT_APPROVED_FOR_PILOT" in packet
    assert p17._has_signed_marker(packet, "P08_PILOT_READY_OWNER_REVIEW_APPROVED")
    assert p17._has_signed_marker(packet, "BIAO_COHORT_APPROVED_FOR_PILOT")
    assert p17._has_signed_marker(packet, "P17_PRODUCTION_CHANGE_WINDOW_APPROVED")
    assert p17._has_signed_marker(packet, "P17_FLAG_MONITORING_ROLLBACK_APPROVED")
    assert p17._has_signed_marker(packet, "P17_DATA_PROTECTION_PRIVACY_APPROVED")


def test_p17_preflight_requires_blocked_pilot_plan_terms_when_dependencies_missing() -> None:
    result = p17.audit_preflight_text(
        "placeholder without pilot plan",
        _blocked_report("p16_blocked"),
        {"summary": {"ok": True, "pilot_ready": "blocked_p03_e2e"}},
        {"summary": {"stage_b_ready": False}},
        _blocked_report("p15_blocked"),
        _blocked_report("p13_blocked"),
        _blocked_report("p14_blocked"),
    )

    assert result["preflight_status"] == "blocked_missing_pilot_prerequisites"
    assert result["implementation_allowed"] is False
    assert any("preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
    assert any("cohort terms" in error for error in result["errors"])
    assert any("exposure terms" in error for error in result["errors"])
    assert any("shadow diff terms" in error for error in result["errors"])
    assert any("RUM/performance terms" in error for error in result["errors"])
    assert any("automatic stop/rollback terms" in error for error in result["errors"])
    assert any("runbook terms" in error for error in result["errors"])


def test_p17_preflight_blocked_doc_terms_are_sufficient_for_consistent_fail_closed_state() -> None:
    result = p17.audit_preflight_text(
        _complete_blocked_doc_text(),
        _blocked_report("p16_blocked"),
        {"summary": {"ok": True, "pilot_ready": "blocked_p03_e2e"}},
        {"summary": {"stage_b_ready": False}},
        _blocked_report("p15_blocked"),
        _blocked_report("p13_blocked"),
        _blocked_report("p14_blocked"),
    )

    assert result["preflight_status"] == "blocked_missing_pilot_prerequisites"
    assert result["implementation_allowed"] is False
    assert result["errors"] == []
