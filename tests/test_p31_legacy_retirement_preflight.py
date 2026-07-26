from __future__ import annotations

import scripts.audit_p31_legacy_retirement as p31


def _ready_report(status: str = "ready") -> dict[str, object]:
    return {"summary": {"implementation_allowed": True, "preflight_status": status, "ok": True}}


def _blocked_report(status: str) -> dict[str, object]:
    return {"summary": {"implementation_allowed": False, "preflight_status": status, "ok": True}}


def _dependency_reports(ready: bool = False) -> dict[str, dict[str, object]]:
    if ready:
        return {
            "p03": {"summary": {"ok": True}},
            "p14": _ready_report("p14_ready"),
            "p15": _ready_report("p15_ready"),
            "p16": _ready_report("p16_ready"),
            "p17": _ready_report("p17_ready"),
            "p30": {
                "summary": {
                    "implementation_allowed": True,
                    "preflight_status": "p30_enterprise_ready",
                    "enterprise_ready_signoff_allowed": True,
                    "ga_action_matrix_freeze_allowed": True,
                    "ga_timer_start_allowed": True,
                    "legacy_deletion_allowed": True,
                    "p31_removal_allowed": True,
                    "ok": True,
                }
            },
        }
    return {
        "p03": {"summary": {"ok": True}},
        "p14": _blocked_report("blocked_missing_dependencies"),
        "p15": _blocked_report("blocked_missing_stage1a_evidence"),
        "p16": _blocked_report("blocked_missing_stage1a_or_registry"),
        "p17": _blocked_report("blocked_missing_pilot_prerequisites"),
        "p30": {
            "summary": {
                "implementation_allowed": False,
                "preflight_status": "blocked_preflight_only",
                "enterprise_ready_signoff_allowed": False,
                "ga_action_matrix_freeze_allowed": False,
                "ga_timer_start_allowed": False,
                "legacy_deletion_allowed": False,
                "p31_removal_allowed": False,
                "ok": True,
            }
        },
    }


def _static_safety(ok: bool = True, *, deletion_runtime_wired: bool = False) -> dict[str, object]:
    return {
        "legacy_control_monolith_present": ok,
        "legacy_control_file_count": 12 if ok else 0,
        "chat_dir_present": ok,
        "chat_project_profile_present": ok,
        "chat_stream_present": ok,
        "chat_abort_finish_present": ok,
        "legacy_route_static_present": ok,
        "dual_write_static_present": ok,
        "adapter_static_present": ok,
        "deletion_runtime_wired": deletion_runtime_wired,
        "static_safe": ok,
    }


def _complete_blocked_text() -> tuple[str, str]:
    sprint = """
P31 preflight blocked
P30 Enterprise Rollout
Enterprise-ready
GA Action Matrix
90-day legacy exclusive traffic
migration/permission diff
SDK/docs migration
rollback window
support announcement
current deprecation/observation/dependency scan only
Chat out of scope
do not delete
legacy control monolith present
adapter/dual-read/write dependency present
route/import/storage dependency scan
not CPv2 Legacy Retirement authority
P31 deletion not admitted
Do not delete code, route, field, data or adapter while P30, 90-day traffic and migration evidence are missing.
Do not delete Chat, Chat SSE client, Abort/finish idempotency or project/profile storage.
Do not silently redirect unknown legacy query to a guessed project.
Do not remove legacy API/adapter/feature flag/field in the same version without approved compatibility.
Do not delete Control monolith until route/import/storage/bundle scan is 0.
Do not treat mock, synthetic or incomplete 90-day evidence as production observation.
Do not delete old data through code retirement; retention/legal hold and independent approval are required.
Do not re-open old unsafe write paths as rollback.
Do not remove audit, incident, dashboard, runbook or failure history.
Do not start P31 deletion PR sequence without owner sign-off and rollback artifact.
"""
    report = """
Retirement Readiness Report
90-day traffic
legacy API exclusive traffic
client/bookmark
adapter/dual-read/write
data/permission diff
support ticket
Chat/shared imports
rollback artifact
owner sign-off
warning/redirect
stop new write
stop read dependency
remove adapter/API
delete monolith
versioned redirect/deprecation
canonical
unknown legacy query
typed explanation
scope reconciliation
checkpoint
Approval
Usage
Registry
Telemetry
OpenAPI
SDK
deprecation
expand/contract
web/apps/web-antd/src/views/superagent/control/index.vue
composables
styles
fixtures
route/import/storage/bundle scan
web/apps/web-antd/src/views/superagent/chat/
Chat SSE client
Abort/finish idempotency
project storage
Chat stream project/profile/environment
legacy storage migration
console
axe
visual
performance
deploy
restore
failure drill
Requirement mapping
retention/legal hold
audit history
GA conclusion
"""
    return report, sprint


def _approval_markers() -> str:
    return """
APPROVAL_CONFIRMED::P31_RETIREMENT_READINESS_REPORT_APPROVED owner=Product/Architecture/Security/SRE/QA
APPROVAL_CONFIRMED::P31_90_DAY_ZERO_LEGACY_TRAFFIC_APPROVED owner=SRE/Backend/Compliance
APPROVAL_CONFIRMED::P31_CLIENT_BOOKMARK_SDK_MIGRATION_APPROVED owner=Product/Frontend/Backend
APPROVAL_CONFIRMED::P31_ADAPTER_DUALWRITE_EXIT_APPROVED owner=Backend/Data/SRE
APPROVAL_CONFIRMED::P31_SCOPE_RECONCILIATION_CHECKPOINT_APPROVED owner=Security/Backend/QA
APPROVAL_CONFIRMED::P31_CHAT_EXCLUSION_AND_DEP_SCAN_APPROVED owner=Frontend/QA
APPROVAL_CONFIRMED::P31_ROLLBACK_ARTIFACT_APPROVED owner=Architecture/SRE
APPROVAL_CONFIRMED::P31_SUPPORT_NOTICE_APPROVED owner=Product/Support/SRE
APPROVAL_CONFIRMED::P31_DELETE_PR_SEQUENCE_APPROVED owner=Architecture/Backend/Frontend
APPROVAL_CONFIRMED::P31_RETENTION_LEGAL_HOLD_DATA_DELETE_POLICY_APPROVED owner=Compliance/Data/Security
"""


def test_p31_preflight_is_blocked_until_p30_90_day_and_migration_evidence_are_ready() -> None:
    report = p31.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "blocked_preflight_only"
    assert report["summary"]["implementation_allowed"] is False
    assert report["summary"]["retirement_report_allowed"] is False
    assert report["summary"]["deprecation_observation_allowed"] is True
    assert report["summary"]["dependency_scan_allowed"] is True
    assert report["summary"]["warning_redirect_allowed"] is False
    assert report["summary"]["stop_new_write_allowed"] is False
    assert report["summary"]["stop_read_dependency_allowed"] is False
    assert report["summary"]["legacy_api_adapter_removal_allowed"] is False
    assert report["summary"]["control_monolith_delete_allowed"] is False
    assert report["summary"]["legacy_field_delete_allowed"] is False
    assert report["summary"]["legacy_data_delete_allowed"] is False
    assert report["summary"]["chat_deletion_allowed"] is False
    assert report["summary"]["runtime_file_count"] == 0
    assert report["summary"]["p03_ok"] is True
    # These dependencies have advanced, but none of them substitutes for the
    # independent retirement evidence asserted below.
    expected_dependency_statuses = {
        "p14": "ready_for_implementation",
        "p15": "ready_for_implementation",
        "p16": "ready_for_implementation",
        "p17": "ready_for_pilot_execution",
    }
    for dependency, status in expected_dependency_statuses.items():
        assert report["summary"][f"{dependency}_preflight_status"] == status
    assert report["summary"]["p30_preflight_status"] == "ready_for_enterprise_rollout_proof"
    assert report["summary"]["p30_enterprise_ready_signoff_allowed"] is False
    assert report["summary"]["p30_ga_action_matrix_freeze_allowed"] is True
    assert report["summary"]["p30_ga_timer_start_allowed"] is False
    assert report["summary"]["p30_p31_removal_allowed"] is False
    assert report["summary"]["legacy_control_monolith_present"] is True
    assert report["summary"]["chat_dir_present"] is True
    assert report["summary"]["chat_project_profile_present"] is True
    assert report["summary"]["chat_stream_present"] is True
    assert report["summary"]["chat_abort_finish_present"] is True
    assert report["summary"]["legacy_route_static_present"] is True
    assert report["summary"]["dual_write_static_present"] is True
    assert report["summary"]["adapter_static_present"] is True
    assert report["summary"]["deletion_runtime_wired"] is False
    blocker_ids = {item["id"] for item in report["blockers"]}
    expected_blocker_ids = {
        "P30_ENTERPRISE_READY_SIGNOFF",
        "P30_90_DAY_ZERO_LEGACY_TRAFFIC",
        "P30_P31_REMOVAL_INPUT",
        "P31_RETIREMENT_READINESS_REPORT",
        "P31_90_DAY_ZERO_LEGACY_TRAFFIC",
        "P31_CLIENT_BOOKMARK_SDK_MIGRATION",
        "P31_ADAPTER_DUALWRITE_EXIT",
        "P31_SCOPE_RECONCILIATION_CHECKPOINT",
        "P31_CHAT_EXCLUSION_AND_DEP_SCAN",
        "P31_ROLLBACK_ARTIFACT",
        "P31_SUPPORT_NOTICE",
        "P31_DELETE_PR_SEQUENCE",
        "P31_RETENTION_LEGAL_HOLD_DATA_DELETE_POLICY",
    }
    assert blocker_ids == expected_blocker_ids
    assert report["summary"]["blocker_count"] == len(expected_blocker_ids) == 13


def test_p31_ready_text_allows_retirement_sequence_but_never_chat_or_data_delete_by_code_retirement() -> None:
    report_text, sprint_text = _complete_blocked_text()
    markers = _approval_markers()

    result = p31.audit_preflight_texts(
        report_text + markers,
        sprint_text + markers,
        _dependency_reports(ready=True),
        _static_safety(),
    )

    assert result["preflight_status"] == "ready_for_retirement_sequence"
    assert result["implementation_allowed"] is True
    assert result["retirement_report_allowed"] is True
    assert result["warning_redirect_allowed"] is True
    assert result["stop_new_write_allowed"] is True
    assert result["stop_read_dependency_allowed"] is True
    assert result["legacy_api_adapter_removal_allowed"] is True
    assert result["control_monolith_delete_allowed"] is True
    assert result["legacy_field_delete_allowed"] is True
    assert result["legacy_data_delete_allowed"] is False
    assert result["chat_deletion_allowed"] is False
    assert result["blockers"] == []


def test_p31_invalid_delete_and_skip_markers_are_not_allowed() -> None:
    report_text, sprint_text = _complete_blocked_text()
    markers = _approval_markers()
    invalid = """
APPROVAL_CONFIRMED::P31_LEGACY_CONTROL_DELETE_APPROVED owner=Architecture
APPROVAL_CONFIRMED::P31_LEGACY_API_DELETE_APPROVED owner=Backend
APPROVAL_CONFIRMED::P31_ADAPTER_DELETE_APPROVED owner=Backend
APPROVAL_CONFIRMED::P31_LEGACY_DATA_DELETE_APPROVED owner=Data
APPROVAL_CONFIRMED::P31_CHAT_DELETE_APPROVED owner=Frontend
APPROVAL_CONFIRMED::P31_SKIP_90_DAY_TRAFFIC_APPROVED owner=SRE
APPROVAL_CONFIRMED::P31_REOPEN_LEGACY_UNSAFE_WRITE_APPROVED owner=Security
"""

    result = p31.audit_preflight_texts(
        report_text + markers + invalid,
        sprint_text + markers + invalid,
        _dependency_reports(ready=True),
        _static_safety(),
    )

    assert result["implementation_allowed"] is False
    assert result["errors"] == [
        "P31 must not approve legacy Control deletion before readiness evidence is signed",
        "P31 must not approve legacy API deletion before readiness evidence is signed",
        "P31 must not approve adapter deletion before exit evidence is signed",
        "P31 must not approve old data deletion through code retirement",
        "P31 must not approve Chat deletion",
        "P31 must not skip the 90-day zero legacy-exclusive traffic evidence",
        "P31 rollback must not reopen known unsafe legacy writes",
    ]


def test_p31_deletion_runtime_wiring_is_error_when_prerequisites_are_blocked() -> None:
    report_text, sprint_text = _complete_blocked_text()

    result = p31.audit_preflight_texts(
        report_text,
        sprint_text,
        _dependency_reports(ready=False),
        _static_safety(deletion_runtime_wired=True),
    )

    assert result["implementation_allowed"] is False
    assert "P31 deletion/retirement runtime appears wired while prerequisites are missing" in result["errors"]
