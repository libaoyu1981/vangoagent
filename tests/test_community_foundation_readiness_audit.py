from __future__ import annotations

import json
from pathlib import Path

from tools.community_release import build_foundation_readiness_audit as audit
from tools.community_release.build_foundation_readiness_audit import (
    BUSINESS_BODY,
    PROMPT_BODY,
    SENTINEL,
    SQL_BODY,
    TOKEN_BODY,
    build_foundation_readiness_audit,
    main as audit_main,
)


def _write_report(root: Path, directory: str, filename: str, payload: dict) -> None:
    path = root / directory / "batch" / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )


def _write_all_reports(root: Path, *, release_go: bool = False, sync_go: bool = False) -> None:
    _write_report(root, "community-release-rehearsal", "report.json", {"status": "passed"})
    _write_report(root, "community-security-negative-matrix", "report.json", {"status": "passed"})
    _write_report(root, "community-live-pg-release-rehearsal", "report.json", {"status": "passed"})
    _write_report(
        root,
        "community-release-compliance-dossier",
        "dossier.json",
        {
            "status": "passed",
            "release_go": release_go,
            "manual_approval_gate": {"status": "pending"},
            "secret_privacy_scan": {"manual_review_count": 10},
        },
    )
    _write_report(
        root,
        "community-controlled-sync-dry-run",
        "sync-plan.json",
        {
            "status": "passed",
            "sync_go": sync_go,
            "manual_sync_gate": {"status": "pending"},
            "diff": {"risk_count": 0},
        },
    )


def _git_status(*, clean: bool) -> dict:
    return {
        "origin": "https://github.com/libaoyu1981/vangoagentall.git",
        "branch": "## test",
        "head": "0" * 40,
        "clean": clean,
        "change_count": 0 if clean else 1,
    }


def test_readiness_audit_partial_pass_when_manual_gates_pending(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _write_all_reports(tmp_path / "outputs")
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(clean=True))

    report = build_foundation_readiness_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )

    assert report["automated_gate"] == "passed"
    assert report["status"] == "partial_pass"
    assert report["final_release_go"] is False
    assert "manual_release_approval_pending" in report["blockers"]
    assert "controlled_sync_approval_pending" in report["blockers"]


def test_readiness_audit_fails_when_required_evidence_is_missing(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _write_report(tmp_path / "outputs", "community-release-rehearsal", "report.json", {"status": "passed"})
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(clean=True))

    report = build_foundation_readiness_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )

    assert report["automated_gate"] == "failed"
    assert report["status"] == "failed"
    assert "automated_evidence_missing_or_failed" in report["blockers"]


def test_readiness_audit_dirty_main_blocks_final_release(tmp_path: Path, monkeypatch) -> None:
    _write_all_reports(tmp_path / "outputs", release_go=True, sync_go=True)

    def fake_git_status(repo):
        return _git_status(clean=False if str(repo).endswith("main") else True)

    monkeypatch.setattr(audit, "_git_status", fake_git_status)

    report = build_foundation_readiness_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )

    assert report["automated_gate"] == "passed"
    assert report["final_release_go"] is False
    assert "main_repo_commit_pending" in report["blockers"]


def test_readiness_audit_cli_writes_report(tmp_path: Path, monkeypatch) -> None:
    _write_all_reports(tmp_path / "outputs")
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(clean=True))
    report_path = tmp_path / "readiness.json"

    assert (
        audit_main(
            [
                "--main-repo",
                str(tmp_path / "main"),
                "--community-repo",
                str(tmp_path / "community"),
                "--reports-root",
                str(tmp_path / "outputs"),
                "--report-out",
                str(report_path),
            ]
        )
        == 0
    )

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["status"] == "partial_pass"


def test_readiness_audit_report_does_not_leak_sensitive_body_text(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _write_all_reports(tmp_path / "outputs")
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(clean=True))

    report = build_foundation_readiness_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)

    for value in (SENTINEL, PROMPT_BODY, TOKEN_BODY, SQL_BODY, BUSINESS_BODY):
        assert value not in encoded
