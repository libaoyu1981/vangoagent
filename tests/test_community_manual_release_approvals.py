from __future__ import annotations

import json
from pathlib import Path

from tools.community_release import verify_manual_release_approvals as approvals_tool
from tools.community_release.verify_manual_release_approvals import (
    APPROVAL_SPECS,
    BUSINESS_BODY,
    PROMPT_BODY,
    SENTINEL,
    SQL_BODY,
    TOKEN_BODY,
    _sha256_file,
    main as approvals_main,
    verify_manual_release_approvals,
)


HEAD = "a" * 40
SBOM_PROVENANCE = {
    "present": True,
    "valid": True,
    "source_head": HEAD,
    "export_manifest_sha256": "sha256:" + "1" * 64,
    "sha256": "sha256:" + "2" * 64,
    "generator": "pytest-carry-forward-review",
    "carry_forward_review_input": True,
}
REVIEW_WARNINGS = ["carry_forward_sbom_not_final_approval"]


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def _patch_head(monkeypatch) -> None:
    monkeypatch.setattr(approvals_tool, "_git_head", lambda repo: HEAD)


def _write_packet(root: Path) -> Path:
    packet = root / "outputs" / "approval-packet.json"
    _write_json(
        packet,
        {
            "schema_version": "community-release-approval-packet-v1",
            "status": "passed",
            "release_go": False,
            "sync_go": False,
            "git": {"main_repo": {"head": HEAD}},
            "release_evidence": {"sbom_provenance": SBOM_PROVENANCE},
        },
    )
    return packet


def _write_all_approvals(root: Path, approval_dir: Path, *, head: str = HEAD) -> None:
    packet = _write_packet(root)
    digest = _sha256_file(packet)
    for filename, approval_id in APPROVAL_SPECS.items():
        _write_json(
            approval_dir / filename,
            {
                "schema_version": "community-release-approval-evidence-v1",
                "approval_id": approval_id,
                "status": "approved",
                "approved_by": "reviewer",
                "approved_at": "2026-07-28T00:00:00Z",
                "main_head": head,
                "approval_packet_path": str(packet.relative_to(root)),
                "approval_packet_sha256": digest,
                "sbom_provenance": SBOM_PROVENANCE,
                "review_warnings": REVIEW_WARNINGS,
            },
        )


def test_manual_approval_gate_pending_when_approval_files_missing(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_head(monkeypatch)

    report = verify_manual_release_approvals(
        main_repo=tmp_path,
        approval_dir=tmp_path / "docs" / "approvals",
    )

    assert report["status"] == "pending"
    assert report["approved_count"] == 0
    assert report["pending_count"] == len(APPROVAL_SPECS)
    assert report["release_approval_go"] is False
    assert report["controlled_sync_approval_go"] is False


def test_manual_approval_gate_approved_when_all_files_match_current_head(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_head(monkeypatch)
    approval_dir = tmp_path / "docs" / "approvals"
    _write_all_approvals(tmp_path, approval_dir)

    report = verify_manual_release_approvals(
        main_repo=tmp_path,
        approval_dir=approval_dir,
    )

    assert report["status"] == "approved"
    assert report["approved_count"] == len(APPROVAL_SPECS)
    assert report["remaining_no_go"] == []


def test_manual_approval_gate_fails_when_approval_head_is_stale(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_head(monkeypatch)
    approval_dir = tmp_path / "docs" / "approvals"
    _write_all_approvals(tmp_path, approval_dir, head="b" * 40)

    report = verify_manual_release_approvals(
        main_repo=tmp_path,
        approval_dir=approval_dir,
    )

    assert report["status"] == "failed"
    assert any(
        finding["rule"] == "main-head-mismatch"
        for item in report["approvals"]
        for finding in item["findings"]
    )


def test_manual_approval_gate_fails_when_packet_hash_does_not_match(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_head(monkeypatch)
    approval_dir = tmp_path / "docs" / "approvals"
    _write_all_approvals(tmp_path, approval_dir)
    first_file = approval_dir / next(iter(APPROVAL_SPECS))
    data = json.loads(first_file.read_text(encoding="utf-8"))
    data["approval_packet_sha256"] = "sha256:" + "0" * 64
    _write_json(first_file, data)

    report = verify_manual_release_approvals(
        main_repo=tmp_path,
        approval_dir=approval_dir,
    )

    assert report["status"] == "failed"
    assert any(
        finding["rule"] == "approval-packet-sha256-mismatch"
        for item in report["approvals"]
        for finding in item["findings"]
    )


def test_manual_approval_gate_fails_when_sbom_provenance_is_missing(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_head(monkeypatch)
    approval_dir = tmp_path / "docs" / "approvals"
    _write_all_approvals(tmp_path, approval_dir)
    first_file = approval_dir / next(iter(APPROVAL_SPECS))
    data = json.loads(first_file.read_text(encoding="utf-8"))
    data.pop("sbom_provenance")
    _write_json(first_file, data)

    report = verify_manual_release_approvals(
        main_repo=tmp_path,
        approval_dir=approval_dir,
    )

    assert report["status"] == "failed"
    assert any(
        finding["rule"] == "sbom-provenance-mismatch"
        for item in report["approvals"]
        for finding in item["findings"]
    )


def test_manual_approval_gate_fails_when_sbom_provenance_is_tampered(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_head(monkeypatch)
    approval_dir = tmp_path / "docs" / "approvals"
    _write_all_approvals(tmp_path, approval_dir)
    first_file = approval_dir / next(iter(APPROVAL_SPECS))
    data = json.loads(first_file.read_text(encoding="utf-8"))
    data["sbom_provenance"]["generator"] = "manually-edited-generator"
    _write_json(first_file, data)

    report = verify_manual_release_approvals(
        main_repo=tmp_path,
        approval_dir=approval_dir,
    )

    assert report["status"] == "failed"
    assert any(
        finding["rule"] == "sbom-provenance-mismatch"
        for item in report["approvals"]
        for finding in item["findings"]
    )


def test_manual_approval_gate_fails_when_required_review_warning_is_missing(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_head(monkeypatch)
    approval_dir = tmp_path / "docs" / "approvals"
    _write_all_approvals(tmp_path, approval_dir)
    first_file = approval_dir / next(iter(APPROVAL_SPECS))
    data = json.loads(first_file.read_text(encoding="utf-8"))
    data["review_warnings"] = []
    _write_json(first_file, data)

    report = verify_manual_release_approvals(
        main_repo=tmp_path,
        approval_dir=approval_dir,
    )

    assert report["status"] == "failed"
    assert any(
        finding["rule"]
        == "review-warning-missing:carry_forward_sbom_not_final_approval"
        for item in report["approvals"]
        for finding in item["findings"]
    )


def test_manual_approval_gate_fails_when_packet_main_head_is_stale(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_head(monkeypatch)
    approval_dir = tmp_path / "docs" / "approvals"
    _write_all_approvals(tmp_path, approval_dir)
    packet = tmp_path / "outputs" / "approval-packet.json"
    data = json.loads(packet.read_text(encoding="utf-8"))
    data["git"]["main_repo"]["head"] = "b" * 40
    _write_json(packet, data)
    digest = _sha256_file(packet)
    for filename in APPROVAL_SPECS:
        approval_file = approval_dir / filename
        approval = json.loads(approval_file.read_text(encoding="utf-8"))
        approval["approval_packet_sha256"] = digest
        _write_json(approval_file, approval)

    report = verify_manual_release_approvals(
        main_repo=tmp_path,
        approval_dir=approval_dir,
    )

    assert report["status"] == "failed"
    assert any(
        finding["rule"] == "approval-packet-main-head-mismatch"
        for item in report["approvals"]
        for finding in item["findings"]
    )


def test_manual_approval_gate_cli_writes_report(tmp_path: Path, monkeypatch) -> None:
    _patch_head(monkeypatch)
    report_out = tmp_path / "manual-approval-gate.json"

    assert (
        approvals_main(
            [
                "--main-repo",
                str(tmp_path),
                "--approval-dir",
                str(tmp_path / "docs" / "approvals"),
                "--report-out",
                str(report_out),
            ]
        )
        == 0
    )

    report = json.loads(report_out.read_text(encoding="utf-8"))
    assert report["status"] == "pending"


def test_manual_approval_gate_report_does_not_leak_sensitive_body_text(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_head(monkeypatch)

    report = verify_manual_release_approvals(
        main_repo=tmp_path,
        approval_dir=tmp_path / "docs" / "approvals",
    )
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)

    assert report["redaction"]["status"] == "passed"
    for value in (SENTINEL, PROMPT_BODY, TOKEN_BODY, SQL_BODY, BUSINESS_BODY):
        assert value not in encoded
