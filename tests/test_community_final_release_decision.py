from __future__ import annotations

import json
from pathlib import Path

from tools.community_release import build_final_release_decision as decision_tool
from tools.community_release.build_final_release_decision import (
    BUSINESS_BODY,
    PROMPT_BODY,
    SENTINEL,
    SQL_BODY,
    TOKEN_BODY,
    build_final_release_decision,
    main as decision_main,
)


HEAD = "a" * 40


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def _git_status(*, clean: bool = True, origin: str = "https://github.com/libaoyu1981/vangoagentall.git") -> dict:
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

    monkeypatch.setattr(decision_tool, "_git_status", fake_status)


def _readiness(*, head: str = HEAD, go: bool = False) -> dict:
    return {
        "schema_version": "community-foundation-readiness-audit-v1",
        "status": "complete" if go else "partial_pass",
        "automated_gate": "passed",
        "final_release_go": go,
        "git": {"main_repo": {"head": head, "clean": True}},
    }


def _packet(*, head: str = HEAD, go: bool = False) -> dict:
    return {
        "schema_version": "community-release-approval-packet-v1",
        "status": "passed",
        "release_go": go,
        "sync_go": go,
        "final_release_go": go,
        "git": {"main_repo": {"head": head, "clean": True}},
    }


def _manual(*, status: str = "pending", head: str = HEAD) -> dict:
    approved = status == "approved"
    return {
        "schema_version": "community-manual-approval-gate-v1",
        "status": status,
        "main_head": head,
        "release_approval_go": approved,
        "controlled_sync_approval_go": approved,
    }


def _sync(*, go: bool = False) -> dict:
    return {
        "schema_version": "community-controlled-sync-dry-run-v1",
        "status": "passed",
        "automated_gate": "passed",
        "sync_go": go,
        "diff": {"risk_count": 0},
    }


def _write_inputs(
    tmp_path: Path,
    *,
    readiness: dict | None = None,
    packet: dict | None = None,
    manual: dict | None = None,
    sync: dict | None = None,
) -> tuple[Path, Path, Path, Path]:
    readiness_path = tmp_path / "readiness.json"
    packet_path = tmp_path / "packet.json"
    manual_path = tmp_path / "manual.json"
    sync_path = tmp_path / "sync.json"
    _write_json(readiness_path, readiness or _readiness())
    _write_json(packet_path, packet or _packet())
    _write_json(manual_path, manual or _manual())
    _write_json(sync_path, sync or _sync())
    return readiness_path, packet_path, manual_path, sync_path


def _build(tmp_path: Path, monkeypatch, **kwargs) -> dict:
    _patch_git(monkeypatch, community_clean=kwargs.pop("community_clean", True))
    readiness_path, packet_path, manual_path, sync_path = _write_inputs(tmp_path, **kwargs)
    return build_final_release_decision(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        readiness_report=readiness_path,
        approval_packet=packet_path,
        manual_approval_gate=manual_path,
        sync_report=sync_path,
    )


def test_final_release_decision_no_go_when_manual_approvals_pending(
    tmp_path: Path,
    monkeypatch,
) -> None:
    report = _build(tmp_path, monkeypatch)

    assert report["status"] == "no_go"
    assert report["final_release_go"] is False
    assert "manual-approval-not-approved" in report["blockers"]
    assert "release-approval-not-granted" in report["blockers"]


def test_final_release_decision_no_go_when_packet_is_stale(
    tmp_path: Path,
    monkeypatch,
) -> None:
    report = _build(
        tmp_path,
        monkeypatch,
        packet=_packet(head="b" * 40),
        manual=_manual(status="approved"),
    )

    assert report["final_release_go"] is False
    assert "approval-packet-main-head-mismatch" in report["blockers"]


def test_final_release_decision_go_when_all_evidence_is_current_and_approved(
    tmp_path: Path,
    monkeypatch,
) -> None:
    report = _build(
        tmp_path,
        monkeypatch,
        readiness=_readiness(go=True),
        packet=_packet(go=True),
        manual=_manual(status="approved"),
        sync=_sync(go=True),
    )

    assert report["status"] == "go"
    assert report["final_release_go"] is True
    assert report["blockers"] == []


def test_final_release_decision_rejects_packet_go_before_manual_approval(
    tmp_path: Path,
    monkeypatch,
) -> None:
    report = _build(
        tmp_path,
        monkeypatch,
        readiness=_readiness(go=True),
        packet=_packet(go=True),
        sync=_sync(go=True),
    )

    assert report["final_release_go"] is False
    assert "manual-approval-not-approved" in report["blockers"]
    assert (
        "approval-packet-release-go-must-remain-false-before-final"
        in report["blockers"]
    )


def test_final_release_decision_rejects_missing_packet_go_after_manual_approval(
    tmp_path: Path,
    monkeypatch,
) -> None:
    report = _build(
        tmp_path,
        monkeypatch,
        readiness=_readiness(go=True),
        packet=_packet(go=False),
        manual=_manual(status="approved"),
        sync=_sync(go=True),
    )

    assert report["final_release_go"] is False
    assert "approval-packet-release-go-not-granted" in report["blockers"]
    assert "approval-packet-sync-go-not-granted" in report["blockers"]
    assert "approval-packet-final-release-go-not-granted" in report["blockers"]


def test_final_release_decision_no_go_when_community_repo_dirty(
    tmp_path: Path,
    monkeypatch,
) -> None:
    report = _build(
        tmp_path,
        monkeypatch,
        readiness=_readiness(go=True),
        packet=_packet(go=True),
        manual=_manual(status="approved"),
        sync=_sync(go=True),
        community_clean=False,
    )

    assert report["final_release_go"] is False
    assert "community-repo-dirty" in report["blockers"]


def test_final_release_decision_cli_writes_json(tmp_path: Path, monkeypatch) -> None:
    _patch_git(monkeypatch)
    readiness_path, packet_path, manual_path, sync_path = _write_inputs(tmp_path)
    report_out = tmp_path / "decision.json"

    assert (
        decision_main(
            [
                "--main-repo",
                str(tmp_path / "main"),
                "--community-repo",
                str(tmp_path / "community"),
                "--readiness-report",
                str(readiness_path),
                "--approval-packet",
                str(packet_path),
                "--manual-approval-gate",
                str(manual_path),
                "--sync-report",
                str(sync_path),
                "--report-out",
                str(report_out),
            ]
        )
        == 0
    )

    report = json.loads(report_out.read_text(encoding="utf-8"))
    assert report["schema_version"] == "community-final-release-decision-v1"
    assert report["status"] == "no_go"


def test_final_release_decision_report_does_not_leak_sensitive_body_text(
    tmp_path: Path,
    monkeypatch,
) -> None:
    report = _build(tmp_path, monkeypatch)
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)

    assert report["redaction"]["status"] == "passed"
    for value in (SENTINEL, PROMPT_BODY, TOKEN_BODY, SQL_BODY, BUSINESS_BODY):
        assert value not in encoded
