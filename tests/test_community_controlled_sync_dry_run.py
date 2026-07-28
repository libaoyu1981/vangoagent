from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tools.community_release import plan_controlled_community_sync as sync_tool
from tools.community_release.plan_controlled_community_sync import (
    BUSINESS_BODY,
    PROMPT_BODY,
    SENTINEL,
    SQL_BODY,
    TOKEN_BODY,
    ControlledSyncPlanError,
    main as sync_main,
    plan_controlled_community_sync,
)


REQUIRED_FILES = (
    "release/COMMUNITY-EXPORT-MANIFEST.json",
    "LICENSE",
    "NOTICE",
    "COMMERCIAL-USE.md",
    "TRADEMARKS.md",
    "SECURITY.md",
    "CONTRIBUTING.md",
    "THIRD-PARTY-NOTICES/README.md",
    "release/SBOM-PROVENANCE.json",
    "sbom/python.cdx.json",
    "sbom/node.cdx.json",
    "sbom/jvm.cdx.json",
)
HEAD = "d" * 40


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _fake_community_repo(path: Path, *, origin: str = "https://github.com/libaoyu1981/vangoagent.git") -> Path:
    (path / ".git").mkdir(parents=True)
    _write(
        path / ".git" / "config",
        f'[remote "origin"]\n\turl = {origin}\n',
    )
    return path


def _candidate(path: Path) -> Path:
    for relative in REQUIRED_FILES:
        _write(path / relative, f"{relative}\n")
    manifest = path / "release/COMMUNITY-EXPORT-MANIFEST.json"
    manifest.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "source_head": HEAD,
                "source_origin": "https://github.com/libaoyu1981/vangoagentall.git",
            },
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    manifest_sha256 = _sha256_file(manifest)
    _write(
        path / "release" / "SBOM-PROVENANCE.json",
        json.dumps(
            {
                "schema_version": "community-sbom-provenance-v1",
                "source_head": HEAD,
                "export_manifest_sha256": manifest_sha256,
                "items": {
                    relative: {
                        "source_head": HEAD,
                        "export_manifest_sha256": manifest_sha256,
                        "sha256": _sha256_file(path / relative),
                    }
                    for relative in (
                        "sbom/python.cdx.json",
                        "sbom/node.cdx.json",
                        "sbom/jvm.cdx.json",
                    )
                },
            },
            sort_keys=True,
        ),
    )
    _write(path / "same.txt", "same\n")
    _write(path / "modified.txt", "candidate\n")
    _write(path / "added.txt", "added\n")
    return path


def _approved_manual_gate(path: Path, *, head: str = HEAD) -> Path:
    _write(
        path,
        json.dumps(
            {
                "schema_version": "community-manual-approval-gate-v1",
                "status": "approved",
                "main_head": head,
                "release_approval_go": True,
                "controlled_sync_approval_go": True,
            },
            sort_keys=True,
        ),
    )
    return path


def _patch_main_git(monkeypatch, *, head: str = HEAD) -> None:
    def fake_git_text(repo: Path, args: list[str]) -> str:
        if args == ["rev-parse", "HEAD"]:
            return head
        if args == ["remote", "get-url", "origin"]:
            return "https://github.com/libaoyu1981/vangoagentall.git"
        return ""

    monkeypatch.setattr(sync_tool, "_git_text", fake_git_text)


def test_controlled_sync_dry_run_classifies_diff_without_syncing(tmp_path: Path, monkeypatch) -> None:
    _patch_main_git(monkeypatch)
    main_repo = tmp_path / "main"
    main_repo.mkdir()
    candidate = _candidate(tmp_path / "candidate")
    community = _fake_community_repo(tmp_path / "community")
    _write(community / "same.txt", "same\n")
    _write(community / "modified.txt", "community\n")
    _write(community / "deleted.txt", "deleted\n")
    _write(community / ".venv" / "local.txt", "local generated file\n")

    report = plan_controlled_community_sync(
        candidate=candidate,
        community_repo=community,
        main_repo=main_repo,
    )
    operations = {item["path"]: item["op"] for item in report["diff"]["operations"]}

    assert report["status"] == "passed"
    assert report["main_head"] == HEAD
    assert report["source_binding_gate"]["status"] == "passed"
    assert report["release_metadata_gate"]["status"] == "passed"
    assert report["candidate_evidence"]["export_manifest_source_head"] == HEAD
    assert report["sync_go"] is False
    assert report["community_repo"]["git_preserved"] is True
    assert operations["same.txt"] == "unchanged"
    assert operations["modified.txt"] == "modify"
    assert operations["added.txt"] == "add"
    assert operations["deleted.txt"] == "delete"
    assert ".git/config" not in operations
    assert ".venv/local.txt" not in operations


def test_controlled_sync_dry_run_consumes_approved_manual_gate(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_main_git(monkeypatch)
    main_repo = tmp_path / "main"
    main_repo.mkdir()
    candidate = _candidate(tmp_path / "candidate")
    community = _fake_community_repo(tmp_path / "community")
    manual_gate = _approved_manual_gate(tmp_path / "manual-approval-gate.json")

    report = plan_controlled_community_sync(
        candidate=candidate,
        community_repo=community,
        main_repo=main_repo,
        manual_approval_gate=manual_gate,
    )

    assert report["status"] == "passed"
    assert report["automated_gate"] == "passed"
    assert report["manual_sync_gate"]["status"] == "approved"
    assert report["sync_go"] is True
    assert report["remaining_no_go"] == []
    assert report["release_boundary"]["controlled_sync_authorized"] is True
    assert report["release_boundary"]["push_authorized"] is False


def test_controlled_sync_dry_run_rejects_wrong_community_origin(tmp_path: Path, monkeypatch) -> None:
    _patch_main_git(monkeypatch)
    main_repo = tmp_path / "main"
    main_repo.mkdir()
    candidate = _candidate(tmp_path / "candidate")
    community = _fake_community_repo(
        tmp_path / "community",
        origin="https://github.com/libaoyu1981/vangoagentall.git",
    )

    with pytest.raises(ControlledSyncPlanError, match="origin"):
        plan_controlled_community_sync(
            candidate=candidate,
            community_repo=community,
            main_repo=main_repo,
        )


def test_controlled_sync_dry_run_rejects_candidate_git_metadata(tmp_path: Path, monkeypatch) -> None:
    _patch_main_git(monkeypatch)
    main_repo = tmp_path / "main"
    main_repo.mkdir()
    candidate = _candidate(tmp_path / "candidate")
    (candidate / ".git").mkdir()
    community = _fake_community_repo(tmp_path / "community")

    with pytest.raises(ControlledSyncPlanError, match="Git metadata"):
        plan_controlled_community_sync(
            candidate=candidate,
            community_repo=community,
            main_repo=main_repo,
        )


def test_controlled_sync_dry_run_fails_when_candidate_source_head_is_missing(tmp_path: Path, monkeypatch) -> None:
    _patch_main_git(monkeypatch)
    main_repo = tmp_path / "main"
    main_repo.mkdir()
    candidate = _candidate(tmp_path / "candidate")
    manifest = candidate / "release" / "COMMUNITY-EXPORT-MANIFEST.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data.pop("source_head")
    manifest.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    community = _fake_community_repo(tmp_path / "community")

    report = plan_controlled_community_sync(
        candidate=candidate,
        community_repo=community,
        main_repo=main_repo,
    )

    assert report["status"] == "failed"
    assert report["automated_gate"] == "failed"
    assert report["source_binding_gate"]["findings"] == [
        {"rule": "candidate-source-head-missing", "path": "release/COMMUNITY-EXPORT-MANIFEST.json"}
    ]


def test_controlled_sync_dry_run_fails_when_candidate_source_head_is_stale(tmp_path: Path, monkeypatch) -> None:
    _patch_main_git(monkeypatch)
    main_repo = tmp_path / "main"
    main_repo.mkdir()
    candidate = _candidate(tmp_path / "candidate")
    manifest = candidate / "release" / "COMMUNITY-EXPORT-MANIFEST.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["source_head"] = "e" * 40
    manifest.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    community = _fake_community_repo(tmp_path / "community")

    report = plan_controlled_community_sync(
        candidate=candidate,
        community_repo=community,
        main_repo=main_repo,
    )

    assert report["status"] == "failed"
    assert report["source_binding_gate"]["findings"] == [
        {"rule": "candidate-source-head-mismatch", "path": "release/COMMUNITY-EXPORT-MANIFEST.json"}
    ]


def test_controlled_sync_dry_run_fails_when_sbom_provenance_is_stale(
    tmp_path: Path, monkeypatch
) -> None:
    _patch_main_git(monkeypatch)
    main_repo = tmp_path / "main"
    main_repo.mkdir()
    candidate = _candidate(tmp_path / "candidate")
    provenance_path = candidate / "release" / "SBOM-PROVENANCE.json"
    data = json.loads(provenance_path.read_text(encoding="utf-8"))
    data["items"]["sbom/node.cdx.json"]["sha256"] = "sha256:" + ("0" * 64)
    provenance_path.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    community = _fake_community_repo(tmp_path / "community")

    report = plan_controlled_community_sync(
        candidate=candidate,
        community_repo=community,
        main_repo=main_repo,
    )

    assert report["status"] == "failed"
    assert report["release_metadata_gate"]["findings"] == [
        {"rule": "sbom-provenance-item-hash-mismatch", "path": "sbom/node.cdx.json"}
    ]


def test_controlled_sync_dry_run_cli_writes_report(tmp_path: Path, monkeypatch) -> None:
    _patch_main_git(monkeypatch)
    main_repo = tmp_path / "main"
    main_repo.mkdir()
    candidate = _candidate(tmp_path / "candidate")
    community = _fake_community_repo(tmp_path / "community")
    report_path = tmp_path / "report.json"

    assert (
        sync_main(
            [
                "--candidate",
                str(candidate),
                "--community-repo",
                str(community),
                "--main-repo",
                str(main_repo),
                "--report-out",
                str(report_path),
            ]
        )
        == 0
    )

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["status"] == "passed"
    assert report["manual_sync_gate"]["status"] == "pending"


def test_controlled_sync_dry_run_report_does_not_leak_sensitive_body_text(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_main_git(monkeypatch)
    main_repo = tmp_path / "main"
    main_repo.mkdir()
    candidate = _candidate(tmp_path / "candidate")
    community = _fake_community_repo(tmp_path / "community")

    report = plan_controlled_community_sync(
        candidate=candidate,
        community_repo=community,
        main_repo=main_repo,
    )
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)

    for value in (SENTINEL, PROMPT_BODY, TOKEN_BODY, SQL_BODY, BUSINESS_BODY):
        assert value not in encoded
