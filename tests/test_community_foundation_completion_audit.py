from __future__ import annotations

import json
from pathlib import Path

from tools.community_release import build_foundation_completion_audit as audit
from tools.community_release.build_foundation_completion_audit import (
    BUSINESS_BODY,
    PROMPT_BODY,
    SENTINEL,
    SQL_BODY,
    TOKEN_BODY,
    ArtifactSpec,
    PhaseSpec,
    build_foundation_completion_audit,
    main as audit_main,
)


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def _write_report(root: Path, directory: str, filename: str, payload: dict) -> None:
    _write(root / directory / "batch" / filename, payload)


def _write_all_reports(
    root: Path,
    *,
    head: str = "0" * 40,
    approved: bool = False,
) -> None:
    _write_report(
        root,
        "community-release-rehearsal",
        "report.json",
        {
            "schema_version": "community-release-rehearsal-v1",
            "status": "passed",
            "main_head": head,
            "git": {"main_repo": {"head": head}},
            "redaction": {"status": "passed"},
        },
    )
    _write_report(
        root,
        "community-security-negative-matrix",
        "report.json",
        {
            "schema_version": "community-security-negative-matrix-v1",
            "status": "passed",
            "main_head": head,
            "git": {"main_repo": {"head": head}},
            "redaction": {"status": "passed"},
        },
    )
    _write_report(
        root,
        "community-live-pg-release-rehearsal",
        "report.json",
        {
            "schema_version": "community-live-pg-release-rehearsal-v1",
            "status": "passed",
            "main_head": head,
            "git": {"main_repo": {"head": head}},
            "redaction": {"status": "passed"},
        },
    )
    _write_report(
        root,
        "community-release-compliance-dossier",
        "dossier.json",
        {
            "schema_version": "community-release-compliance-dossier-v1",
            "status": "passed",
            "automated_gate": "passed",
            "main_head": head,
            "release_metadata": {"sbom_provenance": {"source_head": head}},
            "redaction": {"status": "passed"},
        },
    )
    _write_report(
        root,
        "community-controlled-sync-dry-run",
        "sync-plan.json",
        {
            "status": "passed",
            "automated_gate": "passed",
            "main_head": head,
            "sync_go": approved,
            "remaining_no_go": [] if approved else ["controlled_sync_approval_pending"],
            "redaction": {"status": "passed"},
        },
    )
    _write_report(
        root,
        "community-foundation-readiness-audit",
        "readiness-after-final-handoff.json",
        {
            "schema_version": "community-foundation-readiness-audit-v1",
            "status": "complete" if approved else "partial_pass",
            "automated_gate": "passed",
            "final_release_go": approved,
            "git": {"main_repo": {"head": head}},
            "remaining_no_go": [] if approved else ["manual_release_approval_pending"],
            "redaction": {"status": "passed"},
        },
    )
    _write_report(
        root,
        "community-release-approval-packet",
        "approval-packet.json",
        {
            "schema_version": "community-release-approval-packet-v1",
            "status": "passed",
            "automated_gate": "passed",
            "main_head": head,
            "release_go": approved,
            "sync_go": approved,
            "final_release_go": approved,
            "redaction": {"status": "passed"},
        },
    )
    _write_report(
        root,
        "community-manual-approval-gate",
        "manual-approval-gate.json",
        {
            "schema_version": "community-manual-release-approval-gate-v1",
            "status": "approved" if approved else "pending",
            "main_head": head,
            "release_approval_go": approved,
            "controlled_sync_approval_go": approved,
            "remaining_no_go": [] if approved else ["manual_release_approval_pending"],
            "redaction": {"status": "passed"},
        },
    )
    _write_report(
        root,
        "community-final-release-decision",
        "final-release-decision.json",
        {
            "schema_version": "community-final-release-decision-v1",
            "status": "complete" if approved else "no_go",
            "main_head": head,
            "final_release_go": approved,
            "remaining_no_go": [] if approved else ["manual-approval-not-approved"],
            "redaction": {"status": "passed"},
        },
    )


def _git_status(*, head: str = "0" * 40, clean: bool = True) -> dict:
    return {
        "origin": "https://github.com/libaoyu1981/vangoagentall.git",
        "branch": "## test",
        "head": head,
        "clean": clean,
        "change_count": 0 if clean else 1,
    }


def _patch_small_phase_specs(monkeypatch, main: Path) -> None:
    for path in ("docs/planning/p0.md", "docs/records/p0.md"):
        (main / path).parent.mkdir(parents=True, exist_ok=True)
        (main / path).write_text("ok", encoding="utf-8")
    monkeypatch.setattr(
        audit,
        "PHASES",
        (
            PhaseSpec(
                key="phase_0_safety_contracts",
                label="p0",
                artifacts=(ArtifactSpec("p0_plan", "docs/planning/p0.md"),),
            ),
            PhaseSpec(
                key="phase_1_persistence_quota",
                label="p1",
                artifacts=(ArtifactSpec("p0_record", "docs/records/p0.md"),),
            ),
            PhaseSpec(
                key="phase_2_bootstrap_api_frontend",
                label="p2",
                artifacts=(ArtifactSpec("p0_record", "docs/records/p0.md"),),
            ),
            PhaseSpec(
                key="phase_3_trusted_state_isolation",
                label="p3",
                artifacts=(ArtifactSpec("p0_record", "docs/records/p0.md"),),
                reports=("live_pg_release_rehearsal",),
            ),
            PhaseSpec(
                key="phase_4_policy_execution_points",
                label="p4",
                artifacts=(ArtifactSpec("p0_record", "docs/records/p0.md"),),
                reports=("security_negative_matrix",),
            ),
            PhaseSpec(
                key="phase_5_catalog_v2_biao_cleanup",
                label="p5",
                artifacts=(ArtifactSpec("p0_record", "docs/records/p0.md"),),
                reports=("release_compliance_dossier",),
            ),
            PhaseSpec(
                key="phase_6_release_validation_sync",
                label="p6",
                artifacts=(ArtifactSpec("p0_record", "docs/records/p0.md"),),
                reports=tuple(audit.REPORT_SPECS),
            ),
        ),
    )


def test_completion_audit_no_go_when_manual_approval_is_pending(tmp_path: Path, monkeypatch) -> None:
    head = "1" * 40
    _patch_small_phase_specs(monkeypatch, tmp_path / "main")
    _write_all_reports(tmp_path / "outputs", head=head, approved=False)
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(head=head))

    report = build_foundation_completion_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )

    assert report["status"] == "no_go"
    assert report["completion_go"] is False
    assert report["approval_pending"] is True
    assert "manual_release_and_sync_approval" in report["remaining_no_go"]


def test_completion_audit_fails_when_required_phase_artifact_is_missing(
    tmp_path: Path,
    monkeypatch,
) -> None:
    head = "2" * 40
    _patch_small_phase_specs(monkeypatch, tmp_path / "main")
    (tmp_path / "main" / "docs" / "records" / "p0.md").unlink()
    _write_all_reports(tmp_path / "outputs", head=head, approved=False)
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(head=head))

    report = build_foundation_completion_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )

    assert report["status"] == "failed"
    assert {"rule": "phase-not-proven", "phase": "phase_1_persistence_quota"} in report["findings"]


def test_completion_audit_fails_when_release_report_is_stale(tmp_path: Path, monkeypatch) -> None:
    head = "3" * 40
    _patch_small_phase_specs(monkeypatch, tmp_path / "main")
    _write_all_reports(tmp_path / "outputs", head="4" * 40, approved=False)
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(head=head))

    report = build_foundation_completion_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )

    assert report["status"] == "failed"
    assert {"rule": "stale-current-release-report", "report": "final_decision"} in report["findings"]


def test_completion_audit_selects_current_head_readiness_with_nonstandard_filename(
    tmp_path: Path,
    monkeypatch,
) -> None:
    head = "8" * 40
    _patch_small_phase_specs(monkeypatch, tmp_path / "main")
    _write_all_reports(tmp_path / "outputs", head=head, approved=False)
    standard = (
        tmp_path
        / "outputs"
        / "community-foundation-readiness-audit"
        / "batch"
        / "readiness-after-final-handoff.json"
    )
    standard.unlink()
    custom = (
        tmp_path
        / "outputs"
        / "community-foundation-readiness-audit"
        / "batch-custom"
        / "readiness-after-template-pack.json"
    )
    _write(
        custom,
        {
            "schema_version": "community-foundation-readiness-audit-v1",
            "status": "partial_pass",
            "automated_gate": "passed",
            "git": {"main_repo": {"head": head}},
            "final_release_go": False,
            "redaction": {"status": "passed"},
        },
    )
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(head=head))

    report = build_foundation_completion_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )

    assert report["status"] == "no_go"
    assert report["reports"]["readiness"]["path"] == str(custom)
    assert report["reports"]["readiness"]["discovery"]["selection"] == "current-head"


def test_completion_audit_ignores_newer_stale_readiness_when_current_head_exists(
    tmp_path: Path,
    monkeypatch,
) -> None:
    head = "9" * 40
    _patch_small_phase_specs(monkeypatch, tmp_path / "main")
    _write_all_reports(tmp_path / "outputs", head=head, approved=False)
    stale = (
        tmp_path
        / "outputs"
        / "community-foundation-readiness-audit"
        / "batch-newer-stale"
        / "readiness-after-any-name.json"
    )
    _write(
        stale,
        {
            "schema_version": "community-foundation-readiness-audit-v1",
            "status": "partial_pass",
            "automated_gate": "passed",
            "git": {"main_repo": {"head": "a" * 40}},
            "final_release_go": False,
            "redaction": {"status": "passed"},
        },
    )
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(head=head))

    report = build_foundation_completion_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )

    assert report["status"] == "no_go"
    assert report["reports"]["readiness"]["main_head"] == head
    assert report["reports"]["readiness"]["path"] != str(stale)
    assert report["reports"]["readiness"]["discovery"]["current_head_candidate_count"] == 1


def test_completion_audit_selects_current_head_release_candidate_reports(
    tmp_path: Path,
    monkeypatch,
) -> None:
    head = "b" * 40
    stale_head = "c" * 40
    _patch_small_phase_specs(monkeypatch, tmp_path / "main")
    _write_all_reports(tmp_path / "outputs", head=head, approved=False)
    _write(
        tmp_path
        / "outputs"
        / "community-release-compliance-dossier"
        / "batch-newer-stale"
        / "dossier.json",
        {
            "schema_version": "community-release-compliance-dossier-v1",
            "status": "passed",
            "automated_gate": "passed",
            "main_head": stale_head,
            "release_metadata": {"sbom_provenance": {"source_head": stale_head}},
            "redaction": {"status": "passed"},
        },
    )
    _write(
        tmp_path
        / "outputs"
        / "community-controlled-sync-dry-run"
        / "batch-newer-stale"
        / "sync-plan.json",
        {
            "status": "passed",
            "automated_gate": "passed",
            "main_head": stale_head,
            "sync_go": False,
            "remaining_no_go": ["controlled_sync_approval_pending"],
            "redaction": {"status": "passed"},
        },
    )
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(head=head))

    report = build_foundation_completion_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )

    assert report["status"] == "no_go"
    assert report["reports"]["release_compliance_dossier"]["main_head"] == head
    assert report["reports"]["controlled_sync_dry_run"]["main_head"] == head
    assert (
        report["reports"]["release_compliance_dossier"]["discovery"]["selection"]
        == "current-head"
    )
    assert (
        report["reports"]["controlled_sync_dry_run"]["discovery"]["selection"]
        == "current-head"
    )
    assert (
        report["reports"]["release_compliance_dossier"]["discovery"][
            "current_head_candidate_count"
        ]
        == 1
    )
    assert (
        report["reports"]["controlled_sync_dry_run"]["discovery"][
            "current_head_candidate_count"
        ]
        == 1
    )


def test_completion_audit_selects_current_head_rehearsal_security_reports(
    tmp_path: Path,
    monkeypatch,
) -> None:
    head = "c" * 40
    stale_head = "d" * 40
    _patch_small_phase_specs(monkeypatch, tmp_path / "main")
    _write_all_reports(tmp_path / "outputs", head=head, approved=False)
    stale_reports = (
        (
            "community-release-rehearsal",
            "report.json",
            "community-release-rehearsal-v1",
        ),
        (
            "community-security-negative-matrix",
            "report.json",
            "community-security-negative-matrix-v1",
        ),
        (
            "community-live-pg-release-rehearsal",
            "report.json",
            "community-live-pg-release-rehearsal-v1",
        ),
    )
    for directory, filename, schema in stale_reports:
        _write(
            tmp_path / "outputs" / directory / "batch-newer-stale" / filename,
            {
                "schema_version": schema,
                "status": "passed",
                "main_head": stale_head,
                "git": {"main_repo": {"head": stale_head}},
                "redaction": {"status": "passed"},
            },
        )
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(head=head))

    report = build_foundation_completion_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )

    assert report["status"] == "no_go"
    for key in (
        "sqlite_release_rehearsal",
        "security_negative_matrix",
        "live_pg_release_rehearsal",
    ):
        assert report["reports"][key]["main_head"] == head
        assert report["reports"][key]["discovery"]["selection"] == "current-head"
        assert report["reports"][key]["discovery"]["current_head_candidate_count"] == 1


def test_completion_audit_fails_when_release_candidate_reports_are_stale(
    tmp_path: Path,
    monkeypatch,
) -> None:
    head = "d" * 40
    stale_head = "e" * 40
    _patch_small_phase_specs(monkeypatch, tmp_path / "main")
    _write_all_reports(tmp_path / "outputs", head=head, approved=False)
    dossier = (
        tmp_path
        / "outputs"
        / "community-release-compliance-dossier"
        / "batch"
        / "dossier.json"
    )
    sync_plan = (
        tmp_path
        / "outputs"
        / "community-controlled-sync-dry-run"
        / "batch"
        / "sync-plan.json"
    )
    dossier_data = json.loads(dossier.read_text(encoding="utf-8"))
    dossier_data["main_head"] = stale_head
    dossier_data["release_metadata"]["sbom_provenance"]["source_head"] = stale_head
    _write(dossier, dossier_data)
    sync_data = json.loads(sync_plan.read_text(encoding="utf-8"))
    sync_data["main_head"] = stale_head
    _write(sync_plan, sync_data)
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(head=head))

    report = build_foundation_completion_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )

    assert report["status"] == "failed"
    assert {
        "rule": "stale-current-release-report",
        "report": "release_compliance_dossier",
    } in report["findings"]
    assert {
        "rule": "stale-current-release-report",
        "report": "controlled_sync_dry_run",
    } in report["findings"]


def test_completion_audit_fails_when_rehearsal_security_reports_are_stale(
    tmp_path: Path,
    monkeypatch,
) -> None:
    head = "f" * 40
    stale_head = "1" * 40
    _patch_small_phase_specs(monkeypatch, tmp_path / "main")
    _write_all_reports(tmp_path / "outputs", head=head, approved=False)
    report_paths = {
        "sqlite_release_rehearsal": (
            tmp_path
            / "outputs"
            / "community-release-rehearsal"
            / "batch"
            / "report.json"
        ),
        "security_negative_matrix": (
            tmp_path
            / "outputs"
            / "community-security-negative-matrix"
            / "batch"
            / "report.json"
        ),
        "live_pg_release_rehearsal": (
            tmp_path
            / "outputs"
            / "community-live-pg-release-rehearsal"
            / "batch"
            / "report.json"
        ),
    }
    for path in report_paths.values():
        data = json.loads(path.read_text(encoding="utf-8"))
        data["main_head"] = stale_head
        data["git"]["main_repo"]["head"] = stale_head
        _write(path, data)
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(head=head))

    report = build_foundation_completion_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )

    assert report["status"] == "failed"
    for key in report_paths:
        assert {"rule": "stale-current-release-report", "report": key} in report[
            "findings"
        ]


def test_completion_audit_uses_current_head_failed_live_pg_report(
    tmp_path: Path,
    monkeypatch,
) -> None:
    head = "a" * 40
    stale_head = "b" * 40
    _patch_small_phase_specs(monkeypatch, tmp_path / "main")
    _write_all_reports(tmp_path / "outputs", head=head, approved=False)
    live_report = (
        tmp_path
        / "outputs"
        / "community-live-pg-release-rehearsal"
        / "batch"
        / "report.json"
    )
    secret_dsn = "postgresql://alice:secret@127.0.0.1:5432/vangoagent_prod"
    _write(
        live_report,
        {
            "schema_version": "community-live-pg-release-rehearsal-v1",
            "status": "failed",
            "main_head": head,
            "git": {"main_repo": {"head": head}},
            "environment_gate": {
                "status": "failed",
                "findings": [
                    {
                        "rule": "live-pg-dsn-missing",
                        "dsn": secret_dsn,
                        "message": PROMPT_BODY,
                    }
                ],
            },
            "redaction": {"status": "passed"},
        },
    )
    _write(
        tmp_path
        / "outputs"
        / "community-live-pg-release-rehearsal"
        / "batch-newer-stale"
        / "report.json",
        {
            "schema_version": "community-live-pg-release-rehearsal-v1",
            "status": "passed",
            "main_head": stale_head,
            "git": {"main_repo": {"head": stale_head}},
            "redaction": {"status": "passed"},
        },
    )
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(head=head))

    report = build_foundation_completion_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )

    assert report["status"] == "failed"
    assert report["reports"]["live_pg_release_rehearsal"]["main_head"] == head
    assert report["reports"]["live_pg_release_rehearsal"]["status"] == "failed"
    assert report["reports"]["live_pg_release_rehearsal"]["passed"] is False
    assert (
        report["reports"]["live_pg_release_rehearsal"]["discovery"]["selection"]
        == "current-head"
    )
    assert {
        "rule": "phase-not-proven",
        "phase": "phase_3_trusted_state_isolation",
    } in report["findings"]
    assert {
        "rule": "phase-not-proven",
        "phase": "phase_6_release_validation_sync",
    } in report["findings"]
    assert {
        "rule": "report-environment-gate-failed",
        "report": "live_pg_release_rehearsal",
        "source_rule": "live-pg-dsn-missing",
    } in report["findings"]
    assert {
        "rule": "stale-current-release-report",
        "report": "live_pg_release_rehearsal",
    } not in report["findings"]
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)
    for value in (secret_dsn, "alice", "secret", "127.0.0.1", PROMPT_BODY):
        assert value not in encoded


def test_completion_audit_can_complete_when_all_evidence_and_approvals_pass(
    tmp_path: Path,
    monkeypatch,
) -> None:
    head = "5" * 40
    _patch_small_phase_specs(monkeypatch, tmp_path / "main")
    _write_all_reports(tmp_path / "outputs", head=head, approved=True)
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(head=head))

    report = build_foundation_completion_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )

    assert report["status"] == "complete"
    assert report["completion_go"] is True
    assert report["remaining_no_go"] == []


def test_completion_audit_accepts_final_decision_go_status(
    tmp_path: Path,
    monkeypatch,
) -> None:
    head = "8" * 40
    _patch_small_phase_specs(monkeypatch, tmp_path / "main")
    _write_all_reports(tmp_path / "outputs", head=head, approved=True)
    final_path = (
        tmp_path
        / "outputs"
        / "community-final-release-decision"
        / "batch"
        / "final-release-decision.json"
    )
    final_report = json.loads(final_path.read_text(encoding="utf-8"))
    final_report["status"] = "go"
    _write(final_path, final_report)
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(head=head))

    report = build_foundation_completion_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )

    assert report["reports"]["final_decision"]["status"] == "go"
    assert report["status"] == "complete"
    assert report["completion_go"] is True


def test_completion_audit_cli_writes_report(tmp_path: Path, monkeypatch) -> None:
    head = "6" * 40
    _patch_small_phase_specs(monkeypatch, tmp_path / "main")
    _write_all_reports(tmp_path / "outputs", head=head, approved=False)
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(head=head))
    report_path = tmp_path / "audit.json"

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
    assert report["schema_version"] == "community-foundation-completion-audit-v1"
    assert report["status"] == "no_go"


def test_completion_audit_report_does_not_leak_sensitive_body_text(
    tmp_path: Path,
    monkeypatch,
) -> None:
    head = "7" * 40
    _patch_small_phase_specs(monkeypatch, tmp_path / "main")
    _write_all_reports(tmp_path / "outputs", head=head, approved=False)
    monkeypatch.setattr(audit, "_git_status", lambda repo: _git_status(head=head))

    report = build_foundation_completion_audit(
        main_repo=tmp_path / "main",
        community_repo=tmp_path / "community",
        reports_root=tmp_path / "outputs",
    )
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)

    for value in (SENTINEL, PROMPT_BODY, TOKEN_BODY, SQL_BODY, BUSINESS_BODY):
        assert value not in encoded
