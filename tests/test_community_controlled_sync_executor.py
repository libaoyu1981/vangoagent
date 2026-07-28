from __future__ import annotations

import json
import subprocess
from pathlib import Path

from tools.community_release.execute_controlled_community_sync import (
    BUSINESS_BODY,
    PROMPT_BODY,
    SENTINEL,
    SQL_BODY,
    TOKEN_BODY,
    execute_controlled_community_sync,
    main as executor_main,
)


def _write(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.strip()


def _init_repo(path: Path, origin: str) -> str:
    path.mkdir(parents=True)
    subprocess.run(["git", "init"], cwd=path, check=True, capture_output=True, text=True)
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test User")
    _git(path, "remote", "add", "origin", origin)
    _write(path / "README.md", "initial\n")
    _git(path, "add", "README.md")
    _git(path, "commit", "-m", "init")
    return _git(path, "rev-parse", "HEAD")


def _workspace(tmp_path: Path, *, community_origin: str = "https://github.com/libaoyu1981/vangoagent.git") -> dict:
    main = tmp_path / "main"
    community = tmp_path / "community"
    candidate = tmp_path / "candidate"
    head = _init_repo(main, "https://github.com/libaoyu1981/vangoagentall.git")
    _init_repo(community, community_origin)
    _write(community / "keep.txt", "old\n")
    _write(community / "old.txt", "remove\n")
    _git(community, "add", "keep.txt", "old.txt")
    _git(community, "commit", "-m", "community state")
    candidate.mkdir()
    _write(candidate / "keep.txt", "new\n")
    _write(candidate / "new.txt", "added\n")
    sync = {
        "schema_version": "community-controlled-sync-dry-run-v1",
        "status": "passed",
        "automated_gate": "passed",
        "sync_go": True,
        "main_head": head,
        "candidate": {"path": str(candidate.resolve())},
        "diff": {
            "risk_count": 0,
            "operations_included": True,
            "operations": [
                {"op": "modify", "path": "keep.txt"},
                {"op": "add", "path": "new.txt"},
                {"op": "delete", "path": "old.txt"},
            ],
        },
    }
    preflight = {
        "schema_version": "community-controlled-sync-execution-preflight-v1",
        "status": "go",
        "sync_execution_go": True,
        "main_head": head,
    }
    sync_path = tmp_path / "sync.json"
    preflight_path = tmp_path / "preflight.json"
    _write_json(sync_path, sync)
    _write_json(preflight_path, preflight)
    return {
        "main": main,
        "community": community,
        "candidate": candidate,
        "head": head,
        "sync_path": sync_path,
        "preflight_path": preflight_path,
        "sync": sync,
        "preflight": preflight,
    }


def _run(paths: dict, *, execute: bool = False, branch: str = "codex/community-sync-test") -> dict:
    return execute_controlled_community_sync(
        candidate=paths["candidate"],
        community_repo=paths["community"],
        main_repo=paths["main"],
        sync_plan=paths["sync_path"],
        preflight_report=paths["preflight_path"],
        branch=branch,
        execute=execute,
    )


def test_controlled_sync_executor_ready_mode_does_not_modify_repo(tmp_path: Path) -> None:
    paths = _workspace(tmp_path)

    report = _run(paths)

    assert report["status"] == "ready"
    assert report["sync_performed"] is False
    assert report["operation_counts"] == {"add": 1, "modify": 1, "delete": 1, "unchanged": 0}
    assert (paths["community"] / "keep.txt").read_text(encoding="utf-8") == "old\n"
    assert (paths["community"] / "old.txt").is_file()
    assert not (paths["community"] / "new.txt").exists()
    assert _git(paths["community"], "branch", "--show-current") in {"master", "main"}


def test_controlled_sync_executor_blocks_when_preflight_is_not_go(tmp_path: Path) -> None:
    paths = _workspace(tmp_path)
    preflight = dict(paths["preflight"])
    preflight["status"] = "blocked"
    preflight["sync_execution_go"] = False
    _write_json(paths["preflight_path"], preflight)

    report = _run(paths, execute=True)

    assert report["status"] == "blocked"
    assert report["sync_performed"] is False
    assert "preflight-status-not-go" in report["blockers"]
    assert "sync-execution-not-approved" in report["blockers"]
    assert (paths["community"] / "keep.txt").read_text(encoding="utf-8") == "old\n"


def test_controlled_sync_executor_execute_applies_operations_on_codex_branch(
    tmp_path: Path,
) -> None:
    paths = _workspace(tmp_path)

    report = _run(paths, execute=True, branch="codex/community-sync-approved")

    assert report["status"] == "applied"
    assert report["sync_performed"] is True
    assert report["operation_counts"] == {"add": 1, "modify": 1, "delete": 1, "unchanged": 0}
    assert _git(paths["community"], "branch", "--show-current") == "codex/community-sync-approved"
    assert (paths["community"] / "keep.txt").read_text(encoding="utf-8") == "new\n"
    assert (paths["community"] / "new.txt").read_text(encoding="utf-8") == "added\n"
    assert not (paths["community"] / "old.txt").exists()
    assert report["release_boundary"] == {
        "committed": False,
        "pushed": False,
        "tagged": False,
        "released": False,
    }


def test_controlled_sync_executor_rejects_unsafe_operation_paths(tmp_path: Path) -> None:
    paths = _workspace(tmp_path)
    sync = dict(paths["sync"])
    sync["diff"] = dict(sync["diff"])
    sync["diff"]["operations"] = [{"op": "modify", "path": ".git/config"}]
    _write_json(paths["sync_path"], sync)

    report = _run(paths, execute=True)

    assert report["status"] == "blocked"
    assert report["sync_performed"] is False
    assert "unsafe operation path" in report["blockers"]


def test_controlled_sync_executor_rejects_wrong_community_origin(tmp_path: Path) -> None:
    paths = _workspace(
        tmp_path,
        community_origin="https://github.com/libaoyu1981/vangoagentall.git",
    )

    report = _run(paths, execute=True)

    assert report["status"] == "blocked"
    assert "community-origin-not-public-repo" in report["blockers"]
    assert (paths["community"] / "keep.txt").read_text(encoding="utf-8") == "old\n"


def test_controlled_sync_executor_cli_writes_report(tmp_path: Path) -> None:
    paths = _workspace(tmp_path)
    report_out = tmp_path / "execution.json"

    assert (
        executor_main(
            [
                "--candidate",
                str(paths["candidate"]),
                "--community-repo",
                str(paths["community"]),
                "--main-repo",
                str(paths["main"]),
                "--sync-plan",
                str(paths["sync_path"]),
                "--preflight-report",
                str(paths["preflight_path"]),
                "--branch",
                "codex/community-sync-test",
                "--report-out",
                str(report_out),
            ]
        )
        == 0
    )

    report = json.loads(report_out.read_text(encoding="utf-8"))
    assert report["schema_version"] == "community-controlled-sync-execution-v1"
    assert report["status"] == "ready"
    assert report["sync_performed"] is False


def test_controlled_sync_executor_report_does_not_leak_sensitive_body_text(
    tmp_path: Path,
) -> None:
    paths = _workspace(tmp_path)

    report = _run(paths)
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)

    assert report["redaction"]["status"] == "passed"
    for value in (SENTINEL, PROMPT_BODY, TOKEN_BODY, SQL_BODY, BUSINESS_BODY):
        assert value not in encoded
