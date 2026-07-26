from __future__ import annotations

import scripts.audit_p20_rollup_retention_backup as p20


def _ready_report(status: str = "ready_for_consumer_implementation") -> dict[str, object]:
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


def _static_safety(ok: bool = True) -> dict[str, object]:
    return {
        "usage_get_readonly": ok,
        "restore_default_dry_run": ok,
        "backup_secret_redacted": ok,
        "gateway_restore_closed": ok,
        "gateway_path_redaction": ok,
        "backup_static_safe": ok,
        "legacy_price_catalog_debt": True,
    }


def _approved_decisions() -> str:
    return """
| B-03 Telemetry backend | `approved_for_implementation` | Observability/Data/SRE | signed |
| B-07 retention | `approved_for_implementation` | Compliance/Data | signed |
| B-08 容量与成本包络 | `approved_for_implementation` | Product/Finance/SRE | signed |
"""


def _blocked_decisions() -> str:
    return """
| B-03 Telemetry backend | `reserved_for_p18_stage1b` | Observability/Data/SRE | pending |
| B-07 retention | `blocked_pending_compliance_data_policy` | Compliance/Data | pending |
| B-08 容量与成本包络 | `reserved_for_p18_and_p24_p25_consumers` | Product/Finance/SRE | pending |
"""


def _complete_blocked_text() -> tuple[str, str]:
    sprint = """
P20 preflight blocked
Do not create or wire minute/hour rollup runtime.
Do not execute production restore, restore drill against production, cutover or authority switch.
Do not make new Usage billing, quota or cost authority.
Do not fill missing/late source data with zero.
Do not run unbounded recompute, replay, benchmark or backfill.
Do not shorten retention or bypass legal hold by rollback.
Do not include server absolute paths, secrets, prompt/response/tool args/RAG chunk/IM message/PII in backup DTO, metrics or rollup facts.
Do not rewrite Audit hash chain due to Usage/Telemetry retention.
Do not treat benchmark test points as approved capacity targets.
Do not run Backup/Restore R4 without platform role, step-up/quorum/break-glass and change approval.
old UsageLedger remains authority
partial/stale
not 0
scope/day/model/price version
restore defaults to new target
2× headroom
stop settlement
P21/P26/P27/P28 admission
"""
    adr = """
raw→minute→hour→cold
source of truth
watermark
as_of
coverage
lag
partial/stale
late/out-of-order/replay
idempotent update
recompute window
sealed bucket
reconciliation
tolerance owner
partition/index/compression/replication
hot/warm/cold retention
legal hold
delete SLA
data residency
Audit hash chain
versioned price catalog
currency
exchange-rate date
allocation tags
scope/day/model/price version
backup/restore RPO/RTO
restore verification
restore to new target
2× headroom
dual-read compare
source_event 防重
"""
    return sprint, adr


def test_p20_preflight_is_ready_after_p19_policy_decisions_and_p20_markers() -> None:
    report = p20.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_rollup_backup_preparation"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["implementation_status"] == "core_modules_present"
    assert report["summary"]["rollup_runtime_allowed"] is True
    assert report["summary"]["production_restore_allowed"] is False
    assert report["summary"]["usage_authority_switch_allowed"] is False
    assert report["summary"]["runtime_file_count"] == 5
    assert report["summary"]["proof_file_count"] == 5
    assert report["summary"]["required_proof_file_count"] == 5
    assert report["summary"]["p19_preflight_status"] == "ready_for_consumer_implementation"
    assert report["summary"]["b03_status"] == "approved_for_implementation"
    assert report["summary"]["b07_status"] == "approved_for_implementation"
    assert report["summary"]["b08_status"] == "approved_for_implementation"
    assert report["summary"]["usage_get_readonly"] is True
    assert report["summary"]["backup_static_safe"] is True
    assert report["summary"]["legacy_price_catalog_debt"] is True
    assert report["blockers"] == []


def test_p20_text_accepts_ready_dependencies_and_signed_preparation_markers() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P20_STORAGE_ROLLUP_RETENTION_BACKUP_ADR_APPROVED owner=Data/SRE/Security/Compliance/Finance
APPROVAL_CONFIRMED::P20_RESTORE_DRILL_RPO_RTO_APPROVED owner=SRE/Security/Compliance
APPROVAL_CONFIRMED::P20_FINANCE_PRECISION_PRICE_CATALOG_APPROVED owner=Data/Finance
APPROVAL_CONFIRMED::P20_HEADROOM_BENCHMARK_APPROVED owner=SRE/Data/Finance
APPROVAL_CONFIRMED::P20_CUTOVER_PREPARATION_PLAN_APPROVED owner=Data/SRE/Security/Finance
"""

    result = p20.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _approved_decisions(),
        _ready_report(),
        _static_safety(),
    )

    assert result["preflight_status"] == "ready_for_rollup_backup_preparation"
    assert result["implementation_allowed"] is True
    assert result["rollup_runtime_allowed"] is True
    assert result["production_restore_allowed"] is False
    assert result["usage_authority_switch_allowed"] is False
    assert result["blockers"] == []


def test_p20_authority_switch_and_production_restore_markers_are_not_allowed() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P20_STORAGE_ROLLUP_RETENTION_BACKUP_ADR_APPROVED owner=Data/SRE/Security/Compliance/Finance
APPROVAL_CONFIRMED::P20_RESTORE_DRILL_RPO_RTO_APPROVED owner=SRE/Security/Compliance
APPROVAL_CONFIRMED::P20_FINANCE_PRECISION_PRICE_CATALOG_APPROVED owner=Data/Finance
APPROVAL_CONFIRMED::P20_HEADROOM_BENCHMARK_APPROVED owner=SRE/Data/Finance
APPROVAL_CONFIRMED::P20_CUTOVER_PREPARATION_PLAN_APPROVED owner=Data/SRE/Security/Finance
APPROVAL_CONFIRMED::P20_USAGE_AUTHORITY_SWITCH_APPROVED owner=Data/Finance/SRE
APPROVAL_CONFIRMED::P20_PRODUCTION_RESTORE_APPROVED owner=SRE/Security/Compliance
"""

    result = p20.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _approved_decisions(),
        _ready_report(),
        _static_safety(),
    )

    assert result["usage_authority_switch_allowed"] is False
    assert any("must not approve Usage authority switch" in error for error in result["errors"])
    assert any("must not approve production restore" in error for error in result["errors"])


def test_p20_preflight_requires_terms_when_dependencies_missing() -> None:
    result = p20.audit_preflight_texts(
        "placeholder",
        "placeholder",
        _blocked_decisions(),
        _blocked_report("p19_blocked"),
        _static_safety(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert any("P20 preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
    assert any("ADR missing terms" in error for error in result["errors"])
    assert any("sprint doc missing terms" in error for error in result["errors"])


def test_p20_static_safety_failure_blocks_check() -> None:
    result = p20.audit_preflight_texts(
        *_complete_blocked_text(),
        _blocked_decisions(),
        _blocked_report("p19_blocked"),
        _static_safety(ok=False),
    )

    assert any("P20 static safety failed" in error for error in result["errors"])


def test_p20_blocked_docs_are_sufficient_for_consistent_fail_closed_state() -> None:
    result = p20.audit_preflight_texts(
        *_complete_blocked_text(),
        _blocked_decisions(),
        _blocked_report("p19_blocked"),
        _static_safety(),
    )

    assert result["preflight_status"] == "blocked_preflight_only"
    assert result["implementation_allowed"] is False
    assert result["errors"] == []
