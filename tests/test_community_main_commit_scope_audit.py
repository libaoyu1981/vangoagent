from __future__ import annotations

import json
from pathlib import Path

from tools.community_release import build_main_commit_scope_audit as audit_tool
from tools.community_release.build_main_commit_scope_audit import (
    BUSINESS_BODY,
    PROMPT_BODY,
    SENTINEL,
    SQL_BODY,
    TOKEN_BODY,
    build_main_commit_scope_audit,
    main as audit_main,
)


ROOT = Path(__file__).resolve().parents[1]


def _status(*, origin: str, clean: bool = True) -> dict:
    return {
        "origin": origin,
        "branch": "## test",
        "head": "0" * 40,
        "clean": clean,
        "change_count": 0 if clean else 1,
    }


def _patch_git(
    monkeypatch,
    *,
    changed: dict[str, list[str]],
    community_clean: bool = True,
) -> None:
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

    monkeypatch.setattr(audit_tool, "_git_status", fake_status)
    monkeypatch.setattr(audit_tool, "_changed_paths", lambda repo: changed)


def _write(path: Path, text: str = "x\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def test_commit_scope_audit_classifies_source_and_release_docs(
    tmp_path: Path,
    monkeypatch,
) -> None:
    main = tmp_path / "main"
    community = tmp_path / "community"
    _write(main / "app/community_edition/runtime.py")
    _write(main / "AGENTS.md")
    _write(main / "CLAUDE.md")
    _write(main / "docs/records/batch.md")
    _write(main / "docs/assets/architecture/diagram.png")
    _write(main / "docs/records/legacy-report.md")
    changed = {
        ".gitignore": ["tracked_modified"],
        "AGENTS.md": ["untracked"],
        "CLAUDE.md": ["untracked"],
        "app/community_edition/runtime.py": ["tracked_modified"],
        "docs/assets/architecture/diagram.png": ["untracked"],
        "docs/records/batch.md": ["untracked"],
        "legacy-report.md": ["deleted"],
    }
    _patch_git(monkeypatch, changed=changed)

    report = build_main_commit_scope_audit(main_repo=main, community_repo=community)

    assert report["status"] == "passed"
    assert report["classification"]["source_candidate"]["count"] == 4
    assert report["classification"]["release_evidence_doc"]["count"] == 3
    assert report["recommendation"]["default_include_count"] == 7
    assert report["commit_scope_ready"] is True


def test_commit_scope_audit_excludes_generated_outputs_by_default(
    tmp_path: Path,
    monkeypatch,
) -> None:
    main = tmp_path / "main"
    community = tmp_path / "community"
    _write(main / "outputs/community-release/report.json")
    changed = {"outputs/community-release/report.json": ["untracked"]}
    _patch_git(monkeypatch, changed=changed)

    report = build_main_commit_scope_audit(main_repo=main, community_repo=community)

    assert report["classification"]["generated_local_evidence"]["count"] == 1
    assert report["recommendation"]["default_exclude_count"] == 1
    assert "generated_local_evidence_present" in report["recommendation"]["blockers"]
    assert report["commit_scope_ready"] is False


def test_root_gitignore_excludes_generated_outputs_directory() -> None:
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")

    assert "\noutputs/\n" in f"\n{gitignore}\n"


def test_commit_scope_audit_unknown_root_path_requires_review(
    tmp_path: Path,
    monkeypatch,
) -> None:
    main = tmp_path / "main"
    community = tmp_path / "community"
    _write(main / "scratch.txt")
    changed = {"scratch.txt": ["untracked"]}
    _patch_git(monkeypatch, changed=changed)

    report = build_main_commit_scope_audit(main_repo=main, community_repo=community)

    assert report["classification"]["unknown_review"]["count"] == 1
    assert "unknown_paths_require_review" in report["recommendation"]["blockers"]
    assert report["commit_scope_ready"] is False


def test_commit_scope_audit_dirty_community_repo_fails_identity_gate(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_git(monkeypatch, changed={}, community_clean=False)

    report = build_main_commit_scope_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
    )

    assert report["status"] == "failed"
    assert report["identity_gate"]["status"] == "failed"
    assert any(
        finding["rule"] == "community-repo-dirty"
        for finding in report["identity_gate"]["findings"]
    )


def test_commit_scope_audit_cli_writes_json(tmp_path: Path, monkeypatch) -> None:
    main = tmp_path / "main"
    community = tmp_path / "community"
    _write(main / "tests/test_example.py")
    _patch_git(monkeypatch, changed={"tests/test_example.py": ["tracked_modified"]})
    report_out = tmp_path / "commit-scope-audit.json"

    assert (
        audit_main(
            [
                "--main-repo",
                str(main),
                "--community-repo",
                str(community),
                "--report-out",
                str(report_out),
            ]
        )
        == 0
    )

    report = json.loads(report_out.read_text(encoding="utf-8"))
    assert report["schema_version"] == "community-main-commit-scope-audit-v1"
    assert report["classification"]["source_candidate"]["count"] == 1


def test_commit_scope_audit_report_does_not_leak_sensitive_body_text(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_git(monkeypatch, changed={"app/example.py": ["tracked_modified"]})

    report = build_main_commit_scope_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
    )
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)

    assert report["redaction"]["status"] == "passed"
    for value in (SENTINEL, PROMPT_BODY, TOKEN_BODY, SQL_BODY, BUSINESS_BODY):
        assert value not in encoded
