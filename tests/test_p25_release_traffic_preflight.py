from __future__ import annotations

import scripts.audit_p25_release_traffic as p25


def _ready_report(status: str = "ready_for_implementation") -> dict[str, object]:
    return {"summary": {"implementation_allowed": True, "preflight_status": status, "ok": True}}


def _blocked_report(status: str) -> dict[str, object]:
    return {"summary": {"implementation_allowed": False, "preflight_status": status, "ok": True}}


def _static_safety(ok: bool = True, *, runtime_wired: bool = False) -> dict[str, object]:
    return {
        "legacy_profile_runtime_present": ok,
        "versioned_config_present": ok,
        "release_runtime_wired": runtime_wired,
        "static_safe": ok,
    }


def _dependency_reports(ready: bool = False) -> dict[str, dict[str, object]]:
    base = {
        "p24": _blocked_report("blocked_preflight_only"),
    }
    if ready:
        base.update({key: _ready_report(f"{key}_ready") for key in ("p10", "p12", "p13", "p14", "p16")})
        return base
    base.update(
        {
            "p10": _blocked_report("blocked_missing_approval"),
            "p12": _blocked_report("blocked_missing_p10_or_b06"),
            "p13": _blocked_report("blocked_missing_dependencies"),
            "p14": _blocked_report("blocked_missing_dependencies"),
            "p16": _blocked_report("blocked_missing_stage1a_or_registry"),
        }
    )
    return base


def _complete_blocked_text() -> tuple[str, str]:
    sprint = """
P25 preflight blocked
Do not create or wire CPv2 Revision/Deployment/Endpoint/Traffic Policy runtime while prerequisites are blocked.
Do not enable `control_v2_release`.
Do not cut over, shadow or probe production Endpoint.
Do not mutate active profile/config in place.
Do not bind Stable Endpoint directly to one Revision.
Do not guess active Deployment/Revision for write commands.
Do not allow in-flight Session to switch Revision or Deployment mid-run.
Do not mark missing SecretRef/Network/Capacity/P24 Eval gate as passed.
Do not claim Endpoint or Traffic Policy rollback reverses external side effects.
Do not wire P26 canary, promotion, traffic rollback or deployment consumption from P25.
P10 scope/identity
P12 operation/effect
P13 registry identity
P14 migration/cutover
P16 Project/Agent Shell
B-05 Traffic Policy execution layer
P24 Eval gate
unsupported/no_telemetry
Revision/Manifest
Endpoint/Traffic execution
Release UI/SDK/bootstrap/cutover
control_v2_release
VERSION_SELECTOR_CONFLICT
in-flight Session
previous Deployment
not CPv2 Release authority
"""
    adr = """
draft
immutable Revision
prompt version
model version
tool version
MCP version
skill version
Knowledge snapshot
Memory namespace
policy version
provenance
checksum
Deployment binds revision + environment
SecretRef
provider endpoint
network grant
fail-close
Stable Endpoint
authentication
region
rate/quota
schema contract
SDK contract
Versioned Traffic Policy
Deployments with weights
fencing
If-Match
Idempotency-Key
operation/effect/audit intent
rollback target
VersionSelector
409 VERSION_SELECTOR_CONFLICT
Session pins Deployment and Revision
Drain
old-version-complete
audited terminate
dependency
capacity
P24 Evaluation is additive
unsupported/no_telemetry
bootstrap Deployment
100% Traffic Policy
legacy profile mapping
reconciliation
previous Deployment
does not undo external effects
"""
    return sprint, adr


def test_p25_preflight_is_ready_and_core_modules_are_present_after_signed_inputs() -> None:
    report = p25.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_release_traffic_implementation"
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["revision_manifest_allowed"] is True
    assert report["summary"]["endpoint_traffic_model_allowed"] is True
    assert report["summary"]["traffic_execution_allowed"] is True
    assert report["summary"]["release_ui_sdk_allowed"] is True
    assert report["summary"]["bootstrap_preview_allowed"] is True
    assert report["summary"]["control_v2_release_enabled"] is False
    assert report["summary"]["production_endpoint_cutover_allowed"] is False
    assert report["summary"]["p26_canary_consumption_allowed"] is False
    assert report["summary"]["runtime_file_count"] == len(p25.P25_RUNTIME_CANDIDATE_FILES)
    assert report["summary"]["proof_file_count"] == len(p25.P25_REQUIRED_PROOF_FILES)
    assert report["summary"]["required_proof_file_count"] == len(p25.P25_REQUIRED_PROOF_FILES)
    assert report["summary"]["p10_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p12_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p13_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p14_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p16_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p24_eval_gate_state"] == "available_additive"
    assert report["summary"]["legacy_profile_runtime_present"] is True
    assert report["summary"]["versioned_config_present"] is True
    assert report["summary"]["release_runtime_wired"] is False
    assert report["blockers"] == []


def test_p25_text_accepts_ready_dependencies_and_signed_markers() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P25_B05_TRAFFIC_POLICY_EXECUTION_APPROVED owner=SRE/Runtime/Security
APPROVAL_CONFIRMED::P25_RELEASE_TRAFFIC_ADR_APPROVED owner=Architecture/Product/Security
APPROVAL_CONFIRMED::P25_REVISION_MANIFEST_POLICY_APPROVED owner=Backend/Runtime/Security
APPROVAL_CONFIRMED::P25_ENDPOINT_TRAFFIC_EXECUTION_POLICY_APPROVED owner=SRE/Runtime
APPROVAL_CONFIRMED::P25_VERSION_SELECTOR_STICKINESS_POLICY_APPROVED owner=Backend/Runtime/QA
APPROVAL_CONFIRMED::P25_SECRET_NETWORK_CAPACITY_GATE_APPROVED owner=SRE/Security/Data
APPROVAL_CONFIRMED::P25_BOOTSTRAP_CUTOVER_ROLLBACK_APPROVED owner=SRE/Backend/QA
APPROVAL_CONFIRMED::P25_RELEASE_UI_SDK_BOOTSTRAP_POLICY_APPROVED owner=Frontend/Product/QA
"""

    result = p25.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _dependency_reports(ready=True),
        _static_safety(),
    )

    assert result["preflight_status"] == "ready_for_release_traffic_implementation"
    assert result["implementation_allowed"] is True
    assert result["revision_manifest_allowed"] is True
    assert result["endpoint_traffic_model_allowed"] is True
    assert result["traffic_execution_allowed"] is True
    assert result["release_ui_sdk_allowed"] is True
    assert result["bootstrap_preview_allowed"] is True
    assert result["control_v2_release_enabled"] is False
    assert result["production_endpoint_cutover_allowed"] is False
    assert result["p26_canary_consumption_allowed"] is False
    assert result["blockers"] == []


def test_p25_invalid_release_cutover_and_p26_markers_are_not_allowed() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P25_B05_TRAFFIC_POLICY_EXECUTION_APPROVED owner=SRE/Runtime/Security
APPROVAL_CONFIRMED::P25_RELEASE_TRAFFIC_ADR_APPROVED owner=Architecture/Product/Security
APPROVAL_CONFIRMED::P25_REVISION_MANIFEST_POLICY_APPROVED owner=Backend/Runtime/Security
APPROVAL_CONFIRMED::P25_ENDPOINT_TRAFFIC_EXECUTION_POLICY_APPROVED owner=SRE/Runtime
APPROVAL_CONFIRMED::P25_VERSION_SELECTOR_STICKINESS_POLICY_APPROVED owner=Backend/Runtime/QA
APPROVAL_CONFIRMED::P25_SECRET_NETWORK_CAPACITY_GATE_APPROVED owner=SRE/Security/Data
APPROVAL_CONFIRMED::P25_BOOTSTRAP_CUTOVER_ROLLBACK_APPROVED owner=SRE/Backend/QA
APPROVAL_CONFIRMED::P25_RELEASE_UI_SDK_BOOTSTRAP_POLICY_APPROVED owner=Frontend/Product/QA
APPROVAL_CONFIRMED::P25_CONTROL_V2_RELEASE_ENABLE_APPROVED owner=SRE/Product
APPROVAL_CONFIRMED::P25_PRODUCTION_ENDPOINT_CUTOVER_APPROVED owner=SRE/Product
APPROVAL_CONFIRMED::P25_CLAIM_ROLLBACK_REVERSES_EFFECTS_APPROVED owner=SRE/Product
APPROVAL_CONFIRMED::P25_P26_CANARY_CONSUMPTION_APPROVED owner=SRE/Product
"""

    result = p25.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _dependency_reports(ready=True),
        _static_safety(),
    )

    assert result["control_v2_release_enabled"] is False
    assert result["production_endpoint_cutover_allowed"] is False
    assert result["p26_canary_consumption_allowed"] is False
    assert any("control_v2_release" in error for error in result["errors"])
    assert any("production Endpoint cutover" in error for error in result["errors"])
    assert any("rollback reverses external effects" in error for error in result["errors"])
    assert any("P26 canary consumption" in error for error in result["errors"])


def test_p25_preflight_requires_terms_when_dependencies_missing() -> None:
    result = p25.audit_preflight_texts(
        "placeholder",
        "placeholder",
        _dependency_reports(),
        _static_safety(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert any("P25 preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
    assert any("ADR missing terms" in error for error in result["errors"])
    assert any("sprint doc missing terms" in error for error in result["errors"])


def test_p25_static_safety_failure_blocks_check() -> None:
    result = p25.audit_preflight_texts(
        *_complete_blocked_text(),
        _dependency_reports(),
        _static_safety(ok=False),
    )

    assert any("P25 static safety failed" in error for error in result["errors"])


def test_p25_runtime_wired_while_blocked_is_error() -> None:
    result = p25.audit_preflight_texts(
        *_complete_blocked_text(),
        _dependency_reports(),
        _static_safety(runtime_wired=True),
    )

    assert any("P25 Release/Traffic runtime appears wired" in error for error in result["errors"])


def test_p25_blocked_docs_are_sufficient_for_consistent_fail_closed_state() -> None:
    result = p25.audit_preflight_texts(
        *_complete_blocked_text(),
        _dependency_reports(),
        _static_safety(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert result["errors"] == []
