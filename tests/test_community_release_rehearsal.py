from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.community_release import rehearse_community_release as rehearsal_tool
from tools.community_release.rehearse_community_release import (
    SENTINEL,
    main as rehearsal_main,
    run_sqlite_release_rehearsal,
)


HEAD = "f" * 40


def test_sqlite_release_rehearsal_reports_phase6_evidence(tmp_path: Path) -> None:
    report = run_sqlite_release_rehearsal(
        tmp_path / "rehearsal",
        main_repo=tmp_path,
    )

    assert report["status"] == "passed"
    assert report["main_head"] == ""
    assert report["backend"] == "sqlite"
    assert report["migration"]["status"] == "passed"
    assert report["new_install_restart_concurrency"]["status"] == "passed"
    assert report["rollback"]["status"] == "passed"
    assert report["security_negative"]["status"] == "passed"
    assert report["migration"]["apply"]["applied"] == 2
    assert report["migration"]["repeat_apply"]["applied"] == 0
    assert (
        report["migration"]["repeat_apply"]["already_applied"]
        == report["migration"]["apply"]["applied"]
    )
    assert report["migration"]["biao_workspace_id"] is None
    assert report["migration"]["biao_project"] == "biao"
    assert "project_removed_biao" in report["migration"]["quarantine_reasons"]
    assert report["migration"]["manifest_redacted_sentinel"] is True
    assert report["migration"]["restored_source_digest_matches"] is True
    assert report["new_install_restart_concurrency"]["workspace_count"] == 1
    assert report["new_install_restart_concurrency"]["enabled_agent_count"] == 3
    assert report["new_install_restart_concurrency"]["concurrent_unique_results"] == 1
    assert report["new_install_restart_concurrency"]["readiness_ok"] is True
    assert report["security_negative"]["dangerous_flags_rejected"] is True
    assert SENTINEL not in json.dumps(report, ensure_ascii=False, sort_keys=True)


def test_rehearsal_cli_writes_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rehearsal_tool, "_git_head", lambda repo: HEAD)
    work_dir = tmp_path / "cli-rehearsal"
    report_path = work_dir / "report.json"

    assert rehearsal_main([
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
    assert report["migration"]["biao_workspace_id"] is None


def test_rehearsal_refuses_non_empty_work_dir(tmp_path: Path) -> None:
    work_dir = tmp_path / "not-empty"
    work_dir.mkdir()
    (work_dir / "existing.txt").write_text("preserve evidence", encoding="utf-8")

    with pytest.raises(RuntimeError, match="work directory must be empty"):
        run_sqlite_release_rehearsal(work_dir)
