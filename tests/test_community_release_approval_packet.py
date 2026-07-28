from __future__ import annotations

import json
from pathlib import Path

from tools.community_release import build_release_approval_packet as packet_tool
from tools.community_release.build_release_approval_packet import (
    BUSINESS_BODY,
    PROMPT_BODY,
    SENTINEL,
    SQL_BODY,
    TOKEN_BODY,
    build_release_approval_packet,
    main as packet_main,
)


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )


def _readiness(*, automated_gate: str = "passed", status: str = "partial_pass") -> dict:
    return {
        "schema_version": "community-foundation-readiness-audit-v1",
        "status": status,
        "automated_gate": automated_gate,
        "final_release_go": False,
        "blockers": [
            "manual_release_approval_pending",
            "controlled_sync_approval_pending",
            "main_repo_commit_pending",
        ],
        "remaining_no_go": [
            "manual_release_approval_pending",
            "controlled_sync_approval_pending",
            "main_repo_commit_pending",
        ],
        "git": {
            "main_repo": {"clean": False, "change_count": 3},
            "community_repo": {"clean": True, "change_count": 0},
        },
        "reports": {
            "sqlite_release_rehearsal": {
                "present": True,
                "status": "passed",
                "passed": True,
                "path": "outputs/community-release-rehearsal/batch/report.json",
            },
            "release_compliance_dossier": {
                "present": True,
                "status": "passed",
                "passed": True,
                "path": "outputs/community-release-compliance-dossier/batch/dossier.json",
            },
            "controlled_sync_dry_run": {
                "present": True,
                "status": "passed",
                "passed": True,
                "path": "outputs/community-controlled-sync-dry-run/batch/sync-plan.json",
            },
        },
    }


def _dossier(*, status: str = "passed") -> dict:
    return {
        "schema_version": "community-release-compliance-dossier-v1",
        "status": status,
        "automated_gate": "passed" if status == "passed" else "failed",
        "release_go": False,
        "source_package": {
            "path": "outputs/community-release-compliance-dossier/batch/source-package.zip",
            "sha256": "sha256:" + "a" * 64,
            "bytes": 1234,
        },
        "export_manifest": {
            "present": True,
            "schema_version": "1",
            "sha256": "sha256:" + "b" * 64,
        },
        "public_tree": {"status": "passed", "finding_count": 0},
        "legal_files": {
            "hashes": {
                "LICENSE": "sha256:" + "c" * 64,
                "NOTICE": "sha256:" + "d" * 64,
            }
        },
        "release_metadata": {
            "sbom": {
                "all_valid": True,
                "items": {
                    "sbom/python.cdx.json": {
                        "present": True,
                        "valid_cyclonedx": True,
                        "component_count": 59,
                        "sha256": "sha256:" + "e" * 64,
                    }
                },
            },
            "sbom_provenance": {
                "present": True,
                "valid": True,
                "schema_version": "community-sbom-provenance-v1",
                "source_head": "f" * 40,
                "export_manifest_source_head": "f" * 40,
                "export_manifest_sha256": "sha256:" + "1" * 64,
                "sha256": "sha256:" + "2" * 64,
                "item_count": 3,
                "generator": "batch06x-carry-forward-review",
                "findings": [],
            },
        },
        "secret_privacy_scan": {
            "blocking_count": 0,
            "manual_review_count": 7,
        },
        "manual_approval_gate": {"status": "pending", "release_go": False},
        "remaining_no_go": ["notice_license_manual_review", "privacy_manual_review"],
    }


def _sync_plan(*, status: str = "passed") -> dict:
    return {
        "schema_version": "community-controlled-sync-dry-run-v1",
        "status": status,
        "automated_gate": "passed" if status == "passed" else "failed",
        "sync_go": False,
        "candidate": {"path": "D:/candidate", "file_count": 10},
        "community_repo": {
            "path": "D:/community",
            "file_count_excluding_git": 11,
            "git_preserved": True,
        },
        "candidate_evidence": {
            "export_manifest_present": True,
            "legal_files_present": True,
            "release_metadata_present": True,
            "missing_required": [],
        },
        "diff": {
            "counts": {"add": 1, "modify": 2, "delete": 3, "unchanged": 4},
            "operation_count": 10,
            "operations_included": 10,
            "risk_count": 0,
        },
        "manual_sync_gate": {"status": "pending", "sync_go": False},
        "remaining_no_go": ["controlled_import_approval"],
    }


def _write_inputs(
    tmp_path: Path,
    *,
    readiness: dict | None = None,
    bind_readiness_paths: bool = True,
) -> tuple[Path, Path, Path]:
    readiness_path = tmp_path / "readiness.json"
    dossier_path = tmp_path / "dossier.json"
    sync_path = tmp_path / "sync-plan.json"
    readiness_payload = readiness or _readiness()
    if bind_readiness_paths:
        readiness_payload["reports"]["release_compliance_dossier"]["path"] = str(dossier_path)
        readiness_payload["reports"]["controlled_sync_dry_run"]["path"] = str(sync_path)
    _write_json(readiness_path, readiness_payload)
    _write_json(dossier_path, _dossier())
    _write_json(sync_path, _sync_plan())
    return readiness_path, dossier_path, sync_path


def test_approval_packet_keeps_no_go_when_readiness_is_partial_pass(tmp_path: Path) -> None:
    readiness_path, dossier_path, sync_path = _write_inputs(tmp_path)

    packet, markdown = build_release_approval_packet(
        readiness_report=readiness_path,
        dossier_report=dossier_path,
        sync_report=sync_path,
    )

    assert packet["status"] == "passed"
    assert packet["input_gate"]["status"] == "passed"
    assert packet["release_go"] is False
    assert packet["sync_go"] is False
    assert "main_repo_commit_pending" in packet["blockers"]
    assert len(packet["approval_placeholders"]) == 6
    assert "Release go: false" in markdown


def test_approval_packet_fails_closed_when_readiness_gate_failed(tmp_path: Path) -> None:
    readiness_path, dossier_path, sync_path = _write_inputs(
        tmp_path,
        readiness=_readiness(automated_gate="failed", status="failed"),
    )

    packet, _markdown = build_release_approval_packet(
        readiness_report=readiness_path,
        dossier_report=dossier_path,
        sync_report=sync_path,
    )

    assert packet["status"] == "failed"
    assert packet["automated_gate"] == "failed"
    assert packet["release_go"] is False
    assert any(
        finding["rule"] == "readiness-automated-gate-not-passed"
        for finding in packet["input_gate"]["findings"]
    )


def test_approval_packet_fails_closed_when_readiness_points_to_different_sync_report(
    tmp_path: Path,
) -> None:
    readiness = _readiness()
    readiness["reports"]["controlled_sync_dry_run"]["path"] = str(tmp_path / "old-sync.json")
    readiness_path, dossier_path, sync_path = _write_inputs(
        tmp_path,
        readiness=readiness,
        bind_readiness_paths=False,
    )

    packet, _markdown = build_release_approval_packet(
        readiness_report=readiness_path,
        dossier_report=dossier_path,
        sync_report=sync_path,
    )

    assert packet["status"] == "failed"
    assert any(
        finding["rule"] == "readiness-evidence-path-mismatch"
        and finding["input"] == "sync_plan"
        for finding in packet["input_gate"]["findings"]
    )


def test_approval_packet_extracts_dossier_and_sync_summary_counts(tmp_path: Path) -> None:
    readiness_path, dossier_path, sync_path = _write_inputs(tmp_path)

    packet, markdown = build_release_approval_packet(
        readiness_report=readiness_path,
        dossier_report=dossier_path,
        sync_report=sync_path,
    )

    assert packet["release_evidence"]["source_package"]["sha256"] == "sha256:" + "a" * 64
    assert packet["release_evidence"]["sbom"]["items"]["sbom/python.cdx.json"]["component_count"] == 59
    assert packet["release_evidence"]["sbom_provenance"]["valid"] is True
    assert packet["release_evidence"]["sbom_provenance"]["generator"] == "batch06x-carry-forward-review"
    assert packet["release_evidence"]["sbom_provenance"]["carry_forward_review_input"] is True
    assert packet["release_evidence"]["secret_privacy_scan"]["manual_review_count"] == 7
    assert packet["sync_evidence"]["diff"]["counts"] == {
        "add": 1,
        "modify": 2,
        "delete": 3,
        "unchanged": 4,
    }
    assert packet["sync_evidence"]["diff"]["operation_count"] == 10
    assert "Add/modify/delete/unchanged: 1/2/3/4" in markdown
    assert "### SBOM Provenance" in markdown
    assert "Generator: batch06x-carry-forward-review" in markdown
    assert "Carry-forward review input: true" in markdown


def test_approval_packet_fails_closed_when_sbom_provenance_is_missing(
    tmp_path: Path,
) -> None:
    readiness_path, dossier_path, sync_path = _write_inputs(tmp_path)
    dossier = json.loads(dossier_path.read_text(encoding="utf-8"))
    dossier["release_metadata"].pop("sbom_provenance")
    _write_json(dossier_path, dossier)

    packet, _markdown = build_release_approval_packet(
        readiness_report=readiness_path,
        dossier_report=dossier_path,
        sync_report=sync_path,
    )

    assert packet["status"] == "failed"
    assert any(
        finding["rule"] == "sbom-provenance-missing"
        for finding in packet["input_gate"]["findings"]
    )


def test_approval_packet_fails_closed_when_sbom_provenance_is_invalid(
    tmp_path: Path,
) -> None:
    readiness_path, dossier_path, sync_path = _write_inputs(tmp_path)
    dossier = json.loads(dossier_path.read_text(encoding="utf-8"))
    dossier["release_metadata"]["sbom_provenance"]["valid"] = False
    dossier["release_metadata"]["sbom_provenance"]["findings"] = [
        {"rule": "sbom-provenance-item-hash-mismatch", "path": "sbom/node.cdx.json"}
    ]
    _write_json(dossier_path, dossier)

    packet, _markdown = build_release_approval_packet(
        readiness_report=readiness_path,
        dossier_report=dossier_path,
        sync_report=sync_path,
    )

    assert packet["status"] == "failed"
    assert any(
        finding["rule"] == "sbom-provenance-not-valid"
        for finding in packet["input_gate"]["findings"]
    )


def test_approval_packet_report_does_not_leak_sensitive_body_text(tmp_path: Path) -> None:
    readiness_path, dossier_path, sync_path = _write_inputs(tmp_path)

    packet, markdown = build_release_approval_packet(
        readiness_report=readiness_path,
        dossier_report=dossier_path,
        sync_report=sync_path,
    )
    encoded = json.dumps(packet, ensure_ascii=False, sort_keys=True) + markdown

    assert packet["redaction"]["status"] == "passed"
    for value in (SENTINEL, PROMPT_BODY, TOKEN_BODY, SQL_BODY, BUSINESS_BODY):
        assert value not in encoded


def test_approval_packet_cli_writes_json_and_markdown(tmp_path: Path) -> None:
    readiness_path, dossier_path, sync_path = _write_inputs(tmp_path)
    json_out = tmp_path / "approval-packet.json"
    markdown_out = tmp_path / "approval-packet.md"

    assert (
        packet_main(
            [
                "--readiness-report",
                str(readiness_path),
                "--dossier-report",
                str(dossier_path),
                "--sync-report",
                str(sync_path),
                "--json-out",
                str(json_out),
                "--markdown-out",
                str(markdown_out),
            ]
        )
        == 0
    )

    packet = json.loads(json_out.read_text(encoding="utf-8"))
    markdown = markdown_out.read_text(encoding="utf-8")
    assert packet["status"] == "passed"
    assert packet["release_go"] is False
    assert "# VangoAgent Community Release Approval Packet" in markdown


def test_approval_packet_cli_returns_nonzero_for_missing_input(tmp_path: Path) -> None:
    _write_json(tmp_path / "dossier.json", _dossier())
    _write_json(tmp_path / "sync-plan.json", _sync_plan())

    assert (
        packet_tool.main(
            [
                "--readiness-report",
                str(tmp_path / "missing-readiness.json"),
                "--dossier-report",
                str(tmp_path / "dossier.json"),
                "--sync-report",
                str(tmp_path / "sync-plan.json"),
                "--json-out",
                str(tmp_path / "approval-packet.json"),
                "--markdown-out",
                str(tmp_path / "approval-packet.md"),
            ]
        )
        == 2
    )
