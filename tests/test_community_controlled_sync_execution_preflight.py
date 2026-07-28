from __future__ import annotations

import json
from pathlib import Path

from tools.community_release import build_controlled_sync_execution_preflight as preflight_tool
from tools.community_release.build_controlled_sync_execution_preflight import (
    BUSINESS_BODY,
    PROMPT_BODY,
    SENTINEL,
    SQL_BODY,
    TOKEN_BODY,
    build_controlled_sync_execution_preflight,
    main as preflight_main,
)


HEAD = "d" * 40


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def _git_status(
    *,
    clean: bool = True,
    origin: str = "https://github.com/libaoyu1981/vangoagentall.git",
) -> dict:
    return {
        "origin": origin,
        "branch": "## test",
        "head": HEAD,
        "clean": clean,
        "change_count": 0 if clean else 1,
    }


def _patch_git(monkeypatch, *, community_clean: bool = True) -> None:
    def fake_status(repo: Path) -> dict:
        if str(repo).endswith("community"):
            return _git_status(
                clean=community_clean,
                origin="https://github.com/libaoyu1981/vangoagent.git",
            )
        return _git_status()

    monkeypatch.setattr(preflight_tool, "_git_status", fake_status)


def _final_decision(*, go: bool = False, head: str = HEAD) -> dict:
    return {
        "schema_version": "community-final-release-decision-v1",
        "status": "go" if go else "no_go",
        "main_head": head,
        "final_release_go": go,
        "remaining_no_go": [] if go else ["manual-approval-not-approved"],
        "redaction": {"status": "passed"},
    }


def _completion(*, go: bool = False, head: str = HEAD) -> dict:
    return {
        "schema_version": "community-foundation-completion-audit-v1",
        "status": "complete" if go else "no_go",
        "completion_go": go,
        "final_release_go": go,
        "git": {"main_repo": {"head": head, "clean": True}},
        "remaining_no_go": [] if go else ["manual_release_and_sync_approval"],
        "redaction": {"status": "passed"},
    }


def _sync(*, go: bool = False) -> dict:
    return {
        "schema_version": "community-controlled-sync-dry-run-v1",
        "status": "passed",
        "automated_gate": "passed",
        "main_head": HEAD,
        "sync_go": go,
        "diff": {"risk_count": 0},
        "candidate_evidence": {"export_manifest_source_head": HEAD},
        "source_binding_gate": {"status": "passed", "findings": []},
        "remaining_no_go": [] if go else ["controlled_import_approval"],
    }


def _write_inputs(
    tmp_path: Path,
    *,
    decision: dict | None = None,
    completion: dict | None = None,
    sync: dict | None = None,
) -> tuple[Path, Path, Path]:
    decision_path = tmp_path / "decision.json"
    completion_path = tmp_path / "completion.json"
    sync_path = tmp_path / "sync.json"
    _write_json(decision_path, decision or _final_decision())
    _write_json(completion_path, completion or _completion())
    _write_json(sync_path, sync or _sync())
    return decision_path, completion_path, sync_path


def _build(tmp_path: Path, monkeypatch, **kwargs) -> dict:
    _patch_git(monkeypatch, community_clean=kwargs.pop("community_clean", True))
    decision_path, completion_path, sync_path = _write_inputs(tmp_path, **kwargs)
    return build_controlled_sync_execution_preflight(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        final_decision=decision_path,
        completion_audit=completion_path,
        sync_plan=sync_path,
    )


def test_sync_execution_preflight_blocks_current_no_go_state(
    tmp_path: Path,
    monkeypatch,
) -> None:
    report = _build(tmp_path, monkeypatch)

    assert report["status"] == "blocked"
    assert report["sync_execution_go"] is False
    assert "final-release-not-approved" in report["blockers"]
    assert "completion-go-not-granted" in report["blockers"]
    assert "sync-go-not-granted" in report["blockers"]


def test_sync_execution_preflight_go_when_all_inputs_authorize_sync(
    tmp_path: Path,
    monkeypatch,
) -> None:
    report = _build(
        tmp_path,
        monkeypatch,
        decision=_final_decision(go=True),
        completion=_completion(go=True),
        sync=_sync(go=True),
    )

    assert report["status"] == "go"
    assert report["sync_execution_go"] is True
    assert report["blockers"] == []


def test_sync_execution_preflight_blocks_stale_final_decision(
    tmp_path: Path,
    monkeypatch,
) -> None:
    report = _build(
        tmp_path,
        monkeypatch,
        decision=_final_decision(go=True, head="e" * 40),
        completion=_completion(go=True),
        sync=_sync(go=True),
    )

    assert report["status"] == "blocked"
    assert "final-decision-main-head-mismatch" in report["blockers"]


def test_sync_execution_preflight_blocks_stale_sync_plan(
    tmp_path: Path,
    monkeypatch,
) -> None:
    sync = _sync(go=True)
    sync["main_head"] = "e" * 40
    sync["candidate_evidence"]["export_manifest_source_head"] = "e" * 40

    report = _build(
        tmp_path,
        monkeypatch,
        decision=_final_decision(go=True),
        completion=_completion(go=True),
        sync=sync,
    )

    assert report["status"] == "blocked"
    assert "sync-plan-main-head-mismatch" in report["blockers"]
    assert "sync-plan-candidate-source-head-mismatch" in report["blockers"]


def test_sync_execution_preflight_blocks_dirty_community_repo(
    tmp_path: Path,
    monkeypatch,
) -> None:
    report = _build(
        tmp_path,
        monkeypatch,
        decision=_final_decision(go=True),
        completion=_completion(go=True),
        sync=_sync(go=True),
        community_clean=False,
    )

    assert report["status"] == "blocked"
    assert "community-repo-dirty" in report["blockers"]


def test_sync_execution_preflight_cli_writes_blocked_report(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_git(monkeypatch)
    decision_path, completion_path, sync_path = _write_inputs(tmp_path)
    report_out = tmp_path / "preflight.json"

    assert (
        preflight_main(
            [
                "--main-repo",
                str(tmp_path / "main"),
                "--community-repo",
                str(tmp_path / "community"),
                "--final-decision",
                str(decision_path),
                "--completion-audit",
                str(completion_path),
                "--sync-plan",
                str(sync_path),
                "--report-out",
                str(report_out),
            ]
        )
        == 0
    )

    report = json.loads(report_out.read_text(encoding="utf-8"))
    assert report["schema_version"] == "community-controlled-sync-execution-preflight-v1"
    assert report["status"] == "blocked"


def test_sync_execution_preflight_report_does_not_leak_sensitive_body_text(
    tmp_path: Path,
    monkeypatch,
) -> None:
    report = _build(tmp_path, monkeypatch)
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)

    assert report["redaction"]["status"] == "passed"
    for value in (SENTINEL, PROMPT_BODY, TOKEN_BODY, SQL_BODY, BUSINESS_BODY):
        assert value not in encoded
