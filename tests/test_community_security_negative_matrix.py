from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.community_release import rehearse_security_negative_matrix as matrix_tool
from tools.community_release.rehearse_security_negative_matrix import (
    BUSINESS_BODY,
    PROMPT_BODY,
    SENTINEL,
    SQL_BODY,
    TOKEN_BODY,
    main as matrix_main,
    run_security_negative_matrix,
)


HEAD = "b" * 40


def test_security_negative_matrix_reports_release_facing_evidence(tmp_path: Path) -> None:
    report = run_security_negative_matrix(tmp_path / "matrix", main_repo=tmp_path)

    assert report["status"] == "passed"
    assert report["schema_version"] == "community-security-negative-matrix-v1"
    assert report["main_head"] == ""
    assert report["edition_policy"]["production_startup_refused"] is True
    assert report["edition_policy"]["production_capable"] is False
    assert report["edition_policy"]["unknown_feature_fail_closed"] is True
    assert "runtime.production" in report["edition_policy"]["denied_features"]
    assert "skill.prompt.activate" in report["edition_policy"]["allowed_features"]
    assert report["http_policy"]["automation_im_revalidated"] is True
    assert report["http_policy"]["unknown_routes_default_deny"] is True
    assert (
        report["tool_policy"]["script_tool_required_entitlement"]
        == "skill.script.execute"
    )
    assert (
        report["tool_policy"]["unknown_tool_required_entitlement"]
        == "community.tool.unclassified"
    )
    assert (
        report["tool_policy"]["metadata_missing_required_entitlement"]
        == "community.tool.metadata_missing"
    )
    assert report["tool_policy"]["trusted_read_tool_called_next"] is True
    assert all(
        value == 0
        for value in report["tool_policy"]["denied_tools_called_next"].values()
    )
    assert report["script_skill_policy"]["prompt_skill_activation_allowed"] is True
    assert report["script_skill_policy"]["community_forced_enable_rejected"] is True
    assert report["mcp_policy"]["stdio_command_allowlist_rejected"] is True
    assert (
        report["mcp_policy"]["unmapped_tool_disabled_reason"]
        == "missing_permission_mapping"
    )
    assert (
        report["mcp_policy"]["write_tool_without_adapter_disabled_reason"]
        == "missing_approval_adapter"
    )
    assert (
        report["mcp_policy"]["network_tool_without_allowlist_disabled_reason"]
        == "missing_network_allowlist"
    )
    assert report["mcp_policy"]["external_stdio_disabled"] is True
    assert (
        report["mcp_policy"]["http_oauth_missing_secretref_disabled_reason"]
        == "missing_oauth_secret_ref"
    )
    assert report["mcp_policy"]["http_scope_oauth_token_included"] is False
    assert (
        report["mcp_policy"]["http_runtime_kill_switch_reason"]
        == "runtime_server_kill_switch"
    )
    assert report["subagent_policy"]["executed_tools"] == ["crm_marketing_analyze"]
    assert report["subagent_policy"]["denied_reason"] == "outside_parent_allowed_tools"
    assert report["subagent_policy"]["parent_state_unchanged"] is True
    assert report["subagent_policy"]["transient_parent_state_not_in_child"] is True
    assert report["redaction"]["leaked_body_count"] == 0


def test_security_negative_matrix_cli_writes_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(matrix_tool, "_git_head", lambda repo: HEAD)
    work_dir = tmp_path / "cli-matrix"
    report_path = work_dir / "report.json"

    assert matrix_main([
        "--work-dir",
        str(work_dir),
        "--main-repo",
        str(tmp_path),
        "--report-out",
        str(report_path),
    ]) == 0

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["status"] == "passed"
    assert report["main_head"] == HEAD
    assert report["git"]["main_repo"]["head"] == HEAD
    assert report["mcp_policy"]["http_scope_block_reason"] == "tenant_not_allowlisted"


def test_security_negative_matrix_refuses_non_empty_work_dir(tmp_path: Path) -> None:
    work_dir = tmp_path / "not-empty"
    work_dir.mkdir()
    (work_dir / "existing.txt").write_text("preserve evidence", encoding="utf-8")

    with pytest.raises(RuntimeError, match="work directory must be empty"):
        run_security_negative_matrix(work_dir)


def test_security_negative_matrix_report_does_not_leak_sensitive_body_text(
    tmp_path: Path,
) -> None:
    report = run_security_negative_matrix(tmp_path / "redaction")
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)

    for value in (SENTINEL, PROMPT_BODY, TOKEN_BODY, SQL_BODY, BUSINESS_BODY):
        assert value not in encoded
