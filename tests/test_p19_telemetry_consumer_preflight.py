from __future__ import annotations

import scripts.audit_p19_telemetry_consumer as p19


def _ready_report(status: str = "ready_for_implementation") -> dict[str, object]:
    return {
        "summary": {
            "implementation_allowed": True,
            "preflight_status": status,
            "ok": True,
        }
    }


def _blocked_report(status: str) -> dict[str, object]:
    return {
        "summary": {
            "implementation_allowed": False,
            "preflight_status": status,
            "ok": True,
        }
    }


def _usage_static(ok: bool = True) -> dict[str, object]:
    return {
        "usage_get_present": True,
        "usage_get_readonly": ok,
        "legacy_ingest_count_debt": True,
    }


def _complete_blocked_text() -> tuple[str, str]:
    sprint = """
preflight blocked
Do not create or wire scoped telemetry consumer runtime.
Do not start production backfill, replay or shadow consumer.
Do not perform production dual-read compare.
Do not switch UsageFact to billing, quota or cost authority.
Do not change `/v1/admin/usage` from pure read.
Do not trigger ingest from client GET.
Do not use per-event before/after full-table `COUNT` as ingest success criteria.
Do not map unknown tenant/project/environment/agent/revision/endpoint to default/global.
Do not move content/body across retention or data residency boundary.
Do not replay from the beginning without bounded replay budget.
P20 remains the earliest point
source_system + source_event_id
duplicate facts or duplicate charges
quarantine/DLQ
GET writes = 0
per-event COUNT = 0
P20 admission
old UsageLedger remains authority
"""
    adr = """
partition/order/idempotency/checkpoint/DLQ/replay/scope/quarantine/retention/rollback
source_system + source_event_id
schema_version
transform_version
price_version
superseding/versioned projection
one active fact/projection per source identity
source identity collision
lease/fencing
poison message
tenant_id project_id environment_id agent_id revision_id endpoint_id
price_catalog_ref
source_event_time
prompt response tool args RAG chunk IM message PII secret internal path
dual-read compare
UsageLedger remains authority
GET writes = 0
GET per-event COUNT = 0
consumer_lag duplicate_count quarantine_count dlq_count replay_count
"""
    return sprint, adr


def test_p19_preflight_is_ready_after_p18_p11_p14_and_approvals_are_ready() -> None:
    report = p19.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_consumer_implementation"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["dual_read_compare_allowed"] is True
    assert report["summary"]["usage_authority_switch_allowed"] is False
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["runtime_file_count"] == 4
    assert report["summary"]["proof_file_count"] == 4
    assert report["summary"]["required_proof_file_count"] == 4
    assert report["summary"]["p18_preflight_status"] == "ready_for_isolated_emitter_implementation"
    assert report["summary"]["p11_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p14_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["usage_get_readonly"] is True
    assert report["summary"]["legacy_ingest_count_debt"] is True
    assert report["blockers"] == []


def test_p19_preflight_text_accepts_ready_dependencies_and_signed_markers() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P19_CONSUMER_USAGEFACT_ADR_APPROVED owner=Data/SRE/Security
APPROVAL_CONFIRMED::P19_SOURCE_OF_TRUTH_STAGE_APPROVED owner=Data/SRE
APPROVAL_CONFIRMED::P19_REPLAY_BUDGET_APPROVED owner=SRE/Security
APPROVAL_CONFIRMED::P19_RETENTION_QUARANTINE_POLICY_APPROVED owner=Security/Compliance
"""

    result = p19.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _ready_report("ready_for_isolated_emitter_implementation"),
        _ready_report(),
        _ready_report(),
        _usage_static(),
    )

    assert result["preflight_status"] == "ready_for_consumer_implementation"
    assert result["implementation_allowed"] is True
    assert result["dual_read_compare_allowed"] is True
    assert result["usage_authority_switch_allowed"] is False
    assert result["blockers"] == []


def test_p19_authority_switch_marker_is_never_allowed() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P19_CONSUMER_USAGEFACT_ADR_APPROVED owner=Data/SRE/Security
APPROVAL_CONFIRMED::P19_SOURCE_OF_TRUTH_STAGE_APPROVED owner=Data/SRE
APPROVAL_CONFIRMED::P19_REPLAY_BUDGET_APPROVED owner=SRE/Security
APPROVAL_CONFIRMED::P19_RETENTION_QUARANTINE_POLICY_APPROVED owner=Security/Compliance
APPROVAL_CONFIRMED::P19_USAGEFACT_AUTHORITY_SWITCH_APPROVED owner=Data/Finance
"""

    result = p19.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _ready_report("ready_for_isolated_emitter_implementation"),
        _ready_report(),
        _ready_report(),
        _usage_static(),
    )

    assert result["usage_authority_switch_allowed"] is False
    assert any("must not approve UsageFact authority switch" in error for error in result["errors"])


def test_p19_approval_marker_rejects_placeholders() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P19_CONSUMER_USAGEFACT_ADR_APPROVED owner=libaoyu
APPROVAL_CONFIRMED::P19_SOURCE_OF_TRUTH_STAGE_APPROVED owner=<Data/SRE>
APPROVAL_CONFIRMED::P19_REPLAY_BUDGET_APPROVED owner=libaoyu
APPROVAL_CONFIRMED::P19_RETENTION_QUARANTINE_POLICY_APPROVED owner=libaoyu
"""

    result = p19.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _ready_report("ready_for_isolated_emitter_implementation"),
        _ready_report(),
        _ready_report(),
        _usage_static(),
    )

    blocker_ids = {item["id"] for item in result["blockers"]}
    assert "P19_SOURCE_OF_TRUTH_STAGE" in blocker_ids
    assert result["implementation_allowed"] is False


def test_p19_preflight_requires_terms_when_dependencies_missing() -> None:
    result = p19.audit_preflight_texts(
        "placeholder",
        "placeholder",
        _blocked_report("p18_blocked"),
        _blocked_report("p11_blocked"),
        _blocked_report("p14_blocked"),
        _usage_static(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert any("preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
    assert any("ADR missing terms" in error for error in result["errors"])
    assert any("sprint doc missing terms" in error for error in result["errors"])


def test_p19_usage_get_static_check_fails_if_get_path_writes_or_ingests() -> None:
    usage_static = _usage_static(ok=False)

    result = p19.audit_preflight_texts(
        *_complete_blocked_text(),
        _blocked_report("p18_blocked"),
        _blocked_report("p11_blocked"),
        _blocked_report("p14_blocked"),
        usage_static,
    )

    assert any("/v1/admin/usage static audit failed" in error for error in result["errors"])


def test_p19_blocked_docs_are_sufficient_for_consistent_fail_closed_state() -> None:
    result = p19.audit_preflight_texts(
        *_complete_blocked_text(),
        _blocked_report("p18_blocked"),
        _blocked_report("p11_blocked"),
        _blocked_report("p14_blocked"),
        _usage_static(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert result["errors"] == []
