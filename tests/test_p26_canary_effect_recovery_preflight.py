from __future__ import annotations

import scripts.audit_p26_canary_effect_recovery as p26


def _ready_report(status: str = "ready_for_implementation") -> dict[str, object]:
    return {"summary": {"implementation_allowed": True, "preflight_status": status, "ok": True}}


def _blocked_report(status: str) -> dict[str, object]:
    return {"summary": {"implementation_allowed": False, "preflight_status": status, "ok": True}}


def _static_safety(ok: bool = True, *, runtime_wired: bool = False) -> dict[str, object]:
    return {
        "p12_effect_terms_present": ok,
        "p25_blocks_p26_present": ok,
        "threat_effect_journal_present": ok,
        "knowledge_static_present": True,
        "im_dispatch_static_present": True,
        "canary_runtime_wired": runtime_wired,
        "static_safe": ok,
    }


def _dependency_reports(ready: bool = False) -> dict[str, dict[str, object]]:
    if ready:
        return {key: _ready_report(f"{key}_ready") for key in ("p12", "p20", "p24", "p25")}
    return {
        "p12": _blocked_report("blocked_missing_p10_or_b06"),
        "p20": _blocked_report("blocked_preflight_only"),
        "p24": _blocked_report("blocked_preflight_only"),
        "p25": _blocked_report("blocked_preflight_only"),
    }


def _complete_blocked_text() -> tuple[str, str]:
    sprint = """
P26 preflight blocked
Do not create or wire Canary/Shadow/Traffic rollback runtime while prerequisites are blocked.
Do not start production canary, production shadow replay or production cohort.
Do not allow IM/webhook/high-risk tool external send in shadow.
Do not write prod Memory or prod Knowledge during shadow/canary.
Do not switch in-flight Session Revision or Deployment mid-run.
Do not execute compensation or manual action without Effect Journal owner/ticket/reversible_until/verification.
Do not mark rollback green while outstanding compensation, manual action or irreversible effect remains.
Do not claim traffic pointer rollback reverses external/data-plane effects.
Do not close Incident or full promote without recovery verification=passed.
Do not enable irreversible action without explicit business approval.
P12 operation/effect
P20 rollup/cost/retention
P24 Evaluation
P25 Release/Traffic
Environment/Memory/Knowledge migration
P09 side-effect/rollback direction
B-05 Traffic canary execution
side-effect inventory
shadow external send=0
Memory/Knowledge prod pollution=0
traffic_rolled_back
Effect Journal
manual_action_required
irreversible
verification=passed
not CPv2 Canary/Recovery authority
"""
    adr = """
shadow replay
no external send
IM
webhook
high-risk tool
Knowledge uses immutable snapshot
Memory writes go to ephemeral overlay
automatic stop
prod canary Session pins Revision and Deployment
canary overlay
prod registry/index is not changed
Promote discards overlay by default
independent approval
conflict check
PII check
retention check
audit
Traffic Policy states
canary
observing
promoted
traffic_rolled_back
operation
fencing
idempotency
stops new traffic
previous Deployment
does not claim to undo external or data-plane effects
in-flight Session
drain
old-version-complete
audited terminate
Effect Journal
effect owner
remote_effect_id
side_effect_class
reversible_until
compensation handler
manual runbook
irreversible reason
ticket
verification state
manual_action_required
irreversible
control_state_reverted
outstanding_compensations
irreversible_effects
verification=passed
alert
trace
eval
release
"""
    return sprint, adr


def test_p26_preflight_is_ready_and_core_modules_are_present_after_signed_inputs() -> None:
    report = p26.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_canary_effect_recovery_implementation"
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["shadow_model_allowed"] is True
    assert report["summary"]["canary_model_allowed"] is True
    assert report["summary"]["traffic_stop_model_allowed"] is True
    assert report["summary"]["effect_journal_compensation_model_allowed"] is True
    assert report["summary"]["recovery_verification_model_allowed"] is True
    assert report["summary"]["production_canary_allowed"] is False
    assert report["summary"]["external_send_in_shadow_allowed"] is False
    assert report["summary"]["rollback_reverses_effects_claim_allowed"] is False
    assert report["summary"]["incident_close_allowed"] is False
    assert report["summary"]["runtime_file_count"] == len(p26.P26_RUNTIME_CANDIDATE_FILES)
    assert report["summary"]["proof_file_count"] == len(p26.P26_REQUIRED_PROOF_FILES)
    assert report["summary"]["required_proof_file_count"] == len(p26.P26_REQUIRED_PROOF_FILES)
    assert report["summary"]["p12_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p20_preflight_status"] == "ready_for_rollup_backup_preparation"
    assert report["summary"]["p24_preflight_status"] == "ready_for_evaluation_model_implementation"
    assert report["summary"]["p25_preflight_status"] == "ready_for_release_traffic_implementation"
    assert report["summary"]["p12_effect_terms_present"] is True
    assert report["summary"]["p25_blocks_p26_present"] is True
    assert report["summary"]["threat_effect_journal_present"] is True
    assert report["summary"]["knowledge_static_present"] is True
    assert report["summary"]["im_dispatch_static_present"] is True
    assert report["summary"]["canary_runtime_wired"] is False
    assert report["blockers"] == []


def test_p26_text_accepts_ready_dependencies_and_signed_markers() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P26_ENV_MEMORY_KNOWLEDGE_MIGRATION_APPROVED owner=Security/Data/Backend
APPROVAL_CONFIRMED::P26_P09_SIDE_EFFECT_ROLLBACK_DIRECTION_APPROVED owner=Architecture/Security/SRE
APPROVAL_CONFIRMED::P26_B05_TRAFFIC_CANARY_EXECUTION_APPROVED owner=SRE/Runtime/Security
APPROVAL_CONFIRMED::P26_CANARY_SHADOW_ADR_APPROVED owner=Architecture/Product/Security
APPROVAL_CONFIRMED::P26_SIDE_EFFECT_INVENTORY_APPROVED owner=Backend/SRE/Product
APPROVAL_CONFIRMED::P26_TRAFFIC_STOP_SESSION_POLICY_APPROVED owner=SRE/Runtime/QA
APPROVAL_CONFIRMED::P26_EFFECT_JOURNAL_COMPENSATION_POLICY_APPROVED owner=Security/SRE/Compliance
APPROVAL_CONFIRMED::P26_RECOVERY_VERIFICATION_RUNBOOK_APPROVED owner=SRE/QA/Product
"""

    result = p26.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _dependency_reports(ready=True),
        _static_safety(),
    )

    assert result["preflight_status"] == "ready_for_canary_effect_recovery_implementation"
    assert result["implementation_allowed"] is True
    assert result["shadow_model_allowed"] is True
    assert result["canary_model_allowed"] is True
    assert result["traffic_stop_model_allowed"] is True
    assert result["effect_journal_compensation_model_allowed"] is True
    assert result["recovery_verification_model_allowed"] is True
    assert result["production_canary_allowed"] is False
    assert result["external_send_in_shadow_allowed"] is False
    assert result["rollback_reverses_effects_claim_allowed"] is False
    assert result["incident_close_allowed"] is False
    assert result["blockers"] == []


def test_p26_invalid_production_shadow_and_rollback_markers_are_not_allowed() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P26_ENV_MEMORY_KNOWLEDGE_MIGRATION_APPROVED owner=Security/Data/Backend
APPROVAL_CONFIRMED::P26_P09_SIDE_EFFECT_ROLLBACK_DIRECTION_APPROVED owner=Architecture/Security/SRE
APPROVAL_CONFIRMED::P26_B05_TRAFFIC_CANARY_EXECUTION_APPROVED owner=SRE/Runtime/Security
APPROVAL_CONFIRMED::P26_CANARY_SHADOW_ADR_APPROVED owner=Architecture/Product/Security
APPROVAL_CONFIRMED::P26_SIDE_EFFECT_INVENTORY_APPROVED owner=Backend/SRE/Product
APPROVAL_CONFIRMED::P26_TRAFFIC_STOP_SESSION_POLICY_APPROVED owner=SRE/Runtime/QA
APPROVAL_CONFIRMED::P26_EFFECT_JOURNAL_COMPENSATION_POLICY_APPROVED owner=Security/SRE/Compliance
APPROVAL_CONFIRMED::P26_RECOVERY_VERIFICATION_RUNBOOK_APPROVED owner=SRE/QA/Product
APPROVAL_CONFIRMED::P26_PRODUCTION_CANARY_ENABLE_APPROVED owner=SRE/Product
APPROVAL_CONFIRMED::P26_EXTERNAL_SEND_IN_SHADOW_APPROVED owner=SRE/Security
APPROVAL_CONFIRMED::P26_CLAIM_ROLLBACK_REVERSES_EFFECTS_APPROVED owner=SRE/Product
APPROVAL_CONFIRMED::P26_IRREVERSIBLE_ACTION_GENERAL_APPROVED owner=Product/Compliance
"""

    result = p26.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _dependency_reports(ready=True),
        _static_safety(),
    )

    assert result["production_canary_allowed"] is False
    assert result["external_send_in_shadow_allowed"] is False
    assert result["rollback_reverses_effects_claim_allowed"] is False
    assert any("production canary" in error for error in result["errors"])
    assert any("external send in shadow" in error for error in result["errors"])
    assert any("rollback reverses effects" in error for error in result["errors"])
    assert any("irreversible actions" in error for error in result["errors"])


def test_p26_preflight_requires_terms_when_dependencies_missing() -> None:
    result = p26.audit_preflight_texts(
        "placeholder",
        "placeholder",
        _dependency_reports(),
        _static_safety(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert any("P26 preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
    assert any("ADR missing terms" in error for error in result["errors"])
    assert any("sprint doc missing terms" in error for error in result["errors"])


def test_p26_static_safety_failure_blocks_check() -> None:
    result = p26.audit_preflight_texts(
        *_complete_blocked_text(),
        _dependency_reports(),
        _static_safety(ok=False),
    )

    assert any("P26 static safety failed" in error for error in result["errors"])


def test_p26_runtime_wired_while_blocked_is_error() -> None:
    result = p26.audit_preflight_texts(
        *_complete_blocked_text(),
        _dependency_reports(),
        _static_safety(runtime_wired=True),
    )

    assert any("P26 Canary/Recovery runtime appears wired" in error for error in result["errors"])


def test_p26_blocked_docs_are_sufficient_for_consistent_fail_closed_state() -> None:
    result = p26.audit_preflight_texts(
        *_complete_blocked_text(),
        _dependency_reports(),
        _static_safety(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert result["errors"] == []
