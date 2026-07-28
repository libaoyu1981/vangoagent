from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.community_release import rehearse_live_pg_release as live_pg
from tools.community_release.rehearse_live_pg_release import (
    BUSINESS_BODY,
    PROMPT_BODY,
    SENTINEL,
    SQL_BODY,
    TOKEN_BODY,
    LivePgRehearsalError,
    _redacted_dsn_summary,
    _resolve_pg_dsn,
    main as live_pg_main,
    run_live_pg_release_rehearsal,
)


HEAD = "a" * 40


def test_live_pg_rehearsal_requires_explicit_test_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VANGO_TEST_PG_DSN", raising=False)

    with pytest.raises(LivePgRehearsalError, match="VANGO_TEST_PG_DSN"):
        _resolve_pg_dsn(None)


def test_live_pg_rehearsal_rejects_production_looking_database() -> None:
    with pytest.raises(LivePgRehearsalError, match="test/pytest"):
        _resolve_pg_dsn("postgresql://user:secret@127.0.0.1:5432/vangoagent_prod")


def test_live_pg_rehearsal_redacts_dsn_material() -> None:
    dsn = "postgresql://alice:secret@127.0.0.1:5432/vangoagent_pytest"
    summary = _redacted_dsn_summary(dsn)
    encoded = json.dumps(summary, ensure_ascii=False, sort_keys=True)

    assert summary["database"] == "vangoagent_pytest"
    assert summary["host_present"] is True
    assert summary["user_present"] is True
    assert summary["password_included"] is False
    assert summary["raw_dsn_included"] is False
    assert "secret" not in encoded
    assert "127.0.0.1" not in encoded
    assert "alice" not in encoded
    assert dsn not in encoded


def test_live_pg_rehearsal_refuses_non_empty_work_dir(tmp_path: Path) -> None:
    work_dir = tmp_path / "not-empty"
    work_dir.mkdir()
    (work_dir / "existing.txt").write_text("preserve evidence", encoding="utf-8")

    with pytest.raises(RuntimeError, match="work directory must be empty"):
        run_live_pg_release_rehearsal(
            work_dir,
            pg_dsn="postgresql://user:secret@127.0.0.1:5432/vangoagent_pytest",
        )


def test_live_pg_rehearsal_cli_writes_redacted_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run(
        work_dir: str | Path,
        *,
        pg_dsn: str | None = None,
        main_repo: str | Path | None = None,
    ) -> dict:
        Path(work_dir).mkdir(parents=True, exist_ok=True)
        assert pg_dsn == "postgresql://alice:secret@127.0.0.1:5432/vangoagent_pytest"
        assert main_repo == tmp_path
        return {
            "schema_version": "community-live-pg-release-rehearsal-v1",
            "status": "passed",
            "main_head": HEAD,
            "git": {"main_repo": {"head": HEAD}},
            "dsn": _redacted_dsn_summary(pg_dsn),
            "redaction": {"status": "passed", "leaked_body_count": 0},
        }

    monkeypatch.setattr(live_pg, "run_live_pg_release_rehearsal", fake_run)
    work_dir = tmp_path / "cli"
    report_path = work_dir / "report.json"

    assert live_pg_main(
        [
            "--work-dir",
            str(work_dir),
            "--main-repo",
            str(tmp_path),
            "--pg-dsn",
            "postgresql://alice:secret@127.0.0.1:5432/vangoagent_pytest",
            "--report-out",
            str(report_path),
        ]
    ) == 0

    report = json.loads(report_path.read_text(encoding="utf-8"))
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)
    assert report["status"] == "passed"
    assert report["main_head"] == HEAD
    assert report["git"]["main_repo"]["head"] == HEAD
    assert report["redaction"]["leaked_body_count"] == 0
    for value in (
        SENTINEL,
        PROMPT_BODY,
        TOKEN_BODY,
        SQL_BODY,
        BUSINESS_BODY,
        "secret",
        "127.0.0.1",
    ):
        assert value not in encoded


def test_live_pg_rehearsal_cli_missing_dsn_still_fails_without_failure_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VANGO_TEST_PG_DSN", raising=False)

    with pytest.raises(LivePgRehearsalError, match="VANGO_TEST_PG_DSN"):
        live_pg_main(
            [
                "--work-dir",
                str(tmp_path / "cli"),
                "--main-repo",
                str(tmp_path),
            ]
        )


def test_live_pg_rehearsal_cli_writes_current_head_missing_dsn_failure_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VANGO_TEST_PG_DSN", raising=False)
    monkeypatch.setattr(live_pg, "_git_head", lambda repo: HEAD)
    work_dir = tmp_path / "cli"
    report_path = work_dir / "report.json"

    assert (
        live_pg_main(
            [
                "--work-dir",
                str(work_dir),
                "--main-repo",
                str(tmp_path),
                "--report-out",
                str(report_path),
                "--write-failure-report",
            ]
        )
        == 2
    )

    report = json.loads(report_path.read_text(encoding="utf-8"))
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)
    assert report["status"] == "failed"
    assert report["main_head"] == HEAD
    assert report["git"]["main_repo"]["head"] == HEAD
    assert report["environment_gate"] == {
        "status": "failed",
        "findings": [{"rule": "live-pg-dsn-missing"}],
    }
    assert report["dsn"]["present"] is False
    assert report["redaction"]["status"] == "passed"
    for value in (SENTINEL, PROMPT_BODY, TOKEN_BODY, SQL_BODY, BUSINESS_BODY):
        assert value not in encoded


def test_live_pg_rehearsal_cli_writes_redacted_unsafe_dsn_failure_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(live_pg, "_git_head", lambda repo: HEAD)
    dsn = "postgresql://alice:secret@127.0.0.1:5432/vangoagent_prod"
    work_dir = tmp_path / "cli"
    report_path = work_dir / "report.json"

    assert (
        live_pg_main(
            [
                "--work-dir",
                str(work_dir),
                "--main-repo",
                str(tmp_path),
                "--pg-dsn",
                dsn,
                "--report-out",
                str(report_path),
                "--write-failure-report",
            ]
        )
        == 2
    )

    report = json.loads(report_path.read_text(encoding="utf-8"))
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)
    assert report["status"] == "failed"
    assert report["main_head"] == HEAD
    assert report["environment_gate"]["findings"] == [
        {"rule": "live-pg-dsn-not-test-safe"}
    ]
    assert report["dsn"] == {
        "present": True,
        "parseable": True,
        "database_included": False,
        "host_present": True,
        "port_present": True,
        "user_present": True,
        "password_included": False,
        "raw_dsn_included": False,
    }
    assert report["redaction"]["status"] == "passed"
    for value in (dsn, "alice", "secret", "127.0.0.1", "vangoagent_prod"):
        assert value not in encoded
