from __future__ import annotations

import json
from pathlib import Path

from tools.community_release import build_main_source_commit_preflight as preflight_tool
from tools.community_release.build_main_source_commit_preflight import (
    BUSINESS_BODY,
    PROMPT_BODY,
    SENTINEL,
    SQL_BODY,
    TOKEN_BODY,
    build_main_source_commit_preflight,
    main as preflight_main,
)


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def _commit_scope(*, ready: bool = True, generated_count: int = 0) -> dict:
    blockers = [] if ready else ["unknown_paths_require_review"]
    changed_count = 5
    include_count = changed_count if ready and generated_count == 0 else changed_count - 1
    return {
        "schema_version": "community-main-commit-scope-audit-v1",
        "status": "passed",
        "commit_scope_ready": ready,
        "changed_path_count": changed_count,
        "classification": {
            "generated_local_evidence": {"count": generated_count},
        },
        "recommendation": {
            "blockers": blockers,
            "default_include_count": include_count,
        },
    }


def _readiness(*, automated_gate: str = "passed") -> dict:
    return {
        "schema_version": "community-foundation-readiness-audit-v1",
        "status": "partial_pass",
        "automated_gate": automated_gate,
        "final_release_go": False,
        "blockers": ["manual_release_approval_pending", "main_repo_commit_pending"],
    }


def _approval_packet() -> dict:
    return {
        "schema_version": "community-release-approval-packet-v1",
        "status": "passed",
        "release_go": False,
        "sync_go": False,
    }


def _status(*, origin: str, clean: bool, staged: int = 0) -> dict:
    return {
        "origin": origin,
        "branch": "## test",
        "head": "0" * 40,
        "clean": clean,
        "change_count": 0 if clean else 1,
        "staged_path_count": staged,
    }


def _write_inputs(tmp_path: Path, *, commit_scope: dict | None = None) -> tuple[Path, Path, Path]:
    commit_scope_path = tmp_path / "commit-scope.json"
    readiness_path = tmp_path / "readiness.json"
    approval_path = tmp_path / "approval.json"
    _write_json(commit_scope_path, commit_scope or _commit_scope())
    _write_json(readiness_path, _readiness())
    _write_json(approval_path, _approval_packet())
    return commit_scope_path, readiness_path, approval_path


def _patch_git(monkeypatch, *, community_clean: bool = True, outputs_ignored: bool = True) -> None:
    def fake_status(repo: Path) -> dict:
        if str(repo).endswith("community"):
            return _status(
                origin="https://github.com/libaoyu1981/vangoagent.git",
                clean=community_clean,
            )
        return _status(
            origin="https://github.com/libaoyu1981/vangoagentall.git",
            clean=False,
        )

    monkeypatch.setattr(preflight_tool, "_git_status", fake_status)
    monkeypatch.setattr(preflight_tool, "_outputs_ignored", lambda repo: outputs_ignored)


def test_source_commit_preflight_passes_but_keeps_release_no_go(
    tmp_path: Path,
    monkeypatch,
) -> None:
    commit_scope_path, readiness_path, approval_path = _write_inputs(tmp_path)
    _patch_git(monkeypatch)

    report = build_main_source_commit_preflight(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        commit_scope_report=commit_scope_path,
        readiness_report=readiness_path,
        approval_packet=approval_path,
    )

    assert report["status"] == "passed"
    assert report["source_commit_ready"] is True
    assert report["release_go"] is False
    assert report["sync_go"] is False
    assert report["blockers"] == []


def test_source_commit_preflight_blocks_when_commit_scope_not_ready(
    tmp_path: Path,
    monkeypatch,
) -> None:
    commit_scope_path, readiness_path, approval_path = _write_inputs(
        tmp_path,
        commit_scope=_commit_scope(ready=False),
    )
    _patch_git(monkeypatch)

    report = build_main_source_commit_preflight(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        commit_scope_report=commit_scope_path,
        readiness_report=readiness_path,
        approval_packet=approval_path,
    )

    assert report["source_commit_ready"] is False
    assert "commit-scope-not-ready" in report["blockers"]


def test_source_commit_preflight_blocks_when_generated_evidence_present(
    tmp_path: Path,
    monkeypatch,
) -> None:
    commit_scope_path, readiness_path, approval_path = _write_inputs(
        tmp_path,
        commit_scope=_commit_scope(ready=True, generated_count=1),
    )
    _patch_git(monkeypatch)

    report = build_main_source_commit_preflight(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        commit_scope_report=commit_scope_path,
        readiness_report=readiness_path,
        approval_packet=approval_path,
    )

    assert report["source_commit_ready"] is False
    assert "generated-local-evidence-present" in report["blockers"]


def test_source_commit_preflight_blocks_dirty_community_repo(
    tmp_path: Path,
    monkeypatch,
) -> None:
    commit_scope_path, readiness_path, approval_path = _write_inputs(tmp_path)
    _patch_git(monkeypatch, community_clean=False)

    report = build_main_source_commit_preflight(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        commit_scope_report=commit_scope_path,
        readiness_report=readiness_path,
        approval_packet=approval_path,
    )

    assert report["source_commit_ready"] is False
    assert "community-repo-dirty" in report["blockers"]


def test_source_commit_preflight_blocks_when_outputs_not_ignored(
    tmp_path: Path,
    monkeypatch,
) -> None:
    commit_scope_path, readiness_path, approval_path = _write_inputs(tmp_path)
    _patch_git(monkeypatch, outputs_ignored=False)

    report = build_main_source_commit_preflight(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        commit_scope_report=commit_scope_path,
        readiness_report=readiness_path,
        approval_packet=approval_path,
    )

    assert report["source_commit_ready"] is False
    assert "outputs-directory-not-ignored" in report["blockers"]


def test_source_commit_preflight_cli_writes_json(tmp_path: Path, monkeypatch) -> None:
    commit_scope_path, readiness_path, approval_path = _write_inputs(tmp_path)
    _patch_git(monkeypatch)
    report_out = tmp_path / "preflight.json"

    assert (
        preflight_main(
            [
                "--main-repo",
                str(tmp_path / "main"),
                "--community-repo",
                str(tmp_path / "community"),
                "--commit-scope-report",
                str(commit_scope_path),
                "--readiness-report",
                str(readiness_path),
                "--approval-packet",
                str(approval_path),
                "--report-out",
                str(report_out),
            ]
        )
        == 0
    )

    report = json.loads(report_out.read_text(encoding="utf-8"))
    assert report["schema_version"] == "community-main-source-commit-preflight-v1"
    assert report["source_commit_ready"] is True


def test_source_commit_preflight_report_does_not_leak_sensitive_body_text(
    tmp_path: Path,
    monkeypatch,
) -> None:
    commit_scope_path, readiness_path, approval_path = _write_inputs(tmp_path)
    _patch_git(monkeypatch)

    report = build_main_source_commit_preflight(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        commit_scope_report=commit_scope_path,
        readiness_report=readiness_path,
        approval_packet=approval_path,
    )
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)

    assert report["redaction"]["status"] == "passed"
    for value in (SENTINEL, PROMPT_BODY, TOKEN_BODY, SQL_BODY, BUSINESS_BODY):
        assert value not in encoded
