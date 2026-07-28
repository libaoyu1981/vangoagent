from __future__ import annotations

import json
from pathlib import Path

from tools.community_release import write_manual_approval_templates as templates_tool
from tools.community_release.verify_manual_release_approvals import (
    APPROVAL_SPECS,
    _sha256_file,
    verify_manual_release_approvals,
)
from tools.community_release.write_manual_approval_templates import (
    TEMPLATE_STATUS,
    main as templates_main,
    write_manual_approval_templates,
)


HEAD = "c" * 40


def _write_packet(root: Path) -> Path:
    packet = root / "outputs" / "approval-packet.json"
    packet.parent.mkdir(parents=True, exist_ok=True)
    packet.write_text(
        json.dumps(
            {
                "schema_version": "community-release-approval-packet-v1",
                "status": "passed",
                "release_go": False,
                "sync_go": False,
                "git": {"main_repo": {"head": HEAD}},
                "release_evidence": {
                    "sbom_provenance": {
                        "present": True,
                        "valid": True,
                        "source_head": HEAD,
                        "export_manifest_sha256": "sha256:" + "1" * 64,
                        "sha256": "sha256:" + "2" * 64,
                        "generator": "pytest-carry-forward-review",
                        "carry_forward_review_input": True,
                    }
                },
            },
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    return packet


def _patch_head(monkeypatch) -> None:
    monkeypatch.setattr(templates_tool, "_git_head", lambda repo: HEAD)


def test_template_writer_creates_all_required_non_approving_files(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_head(monkeypatch)
    packet = _write_packet(tmp_path)

    manifest = write_manual_approval_templates(
        main_repo=tmp_path,
        approval_packet=packet,
        out_dir=tmp_path / "outputs" / "templates",
    )

    assert manifest["status"] == "templates_written"
    assert manifest["template_status"] == TEMPLATE_STATUS
    assert manifest["approval_packet_sha256"] == _sha256_file(packet)
    assert len(manifest["files"]) == len(APPROVAL_SPECS)
    for filename, approval_id in APPROVAL_SPECS.items():
        data = json.loads((tmp_path / "outputs" / "templates" / filename).read_text(encoding="utf-8"))
        assert data["schema_version"] == "community-release-approval-evidence-v1"
        assert data["approval_id"] == approval_id
        assert data["status"] == TEMPLATE_STATUS
        assert data["approved_by"] == ""
        assert data["approved_at"] == ""
        assert data["main_head"] == HEAD
        assert data["approval_packet_sha256"] == _sha256_file(packet)
        assert data["sbom_provenance"] == {
            "present": True,
            "valid": True,
            "source_head": HEAD,
            "export_manifest_sha256": "sha256:" + "1" * 64,
            "sha256": "sha256:" + "2" * 64,
            "generator": "pytest-carry-forward-review",
            "carry_forward_review_input": True,
        }
        assert data["review_warnings"] == ["carry_forward_sbom_not_final_approval"]
    assert (tmp_path / "outputs" / "templates" / "README.md").is_file()
    readme = (tmp_path / "outputs" / "templates" / "README.md").read_text(
        encoding="utf-8"
    )
    assert "pytest-carry-forward-review" in readme
    assert "carry_forward_sbom_not_final_approval" in readme
    assert manifest["sbom_provenance"]["generator"] == "pytest-carry-forward-review"
    assert manifest["review_warnings"] == ["carry_forward_sbom_not_final_approval"]


def test_template_writer_refuses_non_empty_output_directory(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_head(monkeypatch)
    packet = _write_packet(tmp_path)
    out_dir = tmp_path / "outputs" / "templates"
    out_dir.mkdir(parents=True)
    (out_dir / "existing.txt").write_text("x", encoding="utf-8")

    try:
        write_manual_approval_templates(
            main_repo=tmp_path,
            approval_packet=packet,
            out_dir=out_dir,
        )
    except RuntimeError as exc:
        assert "not empty" in str(exc)
    else:
        raise AssertionError("expected non-empty output directory to be rejected")


def test_template_writer_rejects_stale_approval_packet_head(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_head(monkeypatch)
    packet = _write_packet(tmp_path)
    data = json.loads(packet.read_text(encoding="utf-8"))
    data["git"]["main_repo"]["head"] = "d" * 40
    packet.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")

    try:
        write_manual_approval_templates(
            main_repo=tmp_path,
            approval_packet=packet,
            out_dir=tmp_path / "outputs" / "templates",
        )
    except RuntimeError as exc:
        assert "main head mismatch" in str(exc)
    else:
        raise AssertionError("expected stale approval packet head to be rejected")


def test_template_writer_cli_returns_structured_failure_for_stale_packet(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    _patch_head(monkeypatch)
    packet = _write_packet(tmp_path)
    data = json.loads(packet.read_text(encoding="utf-8"))
    data["git"]["main_repo"]["head"] = "d" * 40
    packet.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    out_dir = tmp_path / "outputs" / "templates"

    assert (
        templates_main(
            [
                "--main-repo",
                str(tmp_path),
                "--approval-packet",
                str(packet),
                "--out-dir",
                str(out_dir),
            ]
        )
        == 2
    )

    emitted = json.loads(capsys.readouterr().out)
    assert emitted["status"] == "failed"
    assert "main head mismatch" in emitted["error"]
    assert not out_dir.exists()


def test_generated_templates_are_rejected_by_manual_approval_gate(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _patch_head(monkeypatch)
    packet = _write_packet(tmp_path)
    out_dir = tmp_path / "outputs" / "templates"
    write_manual_approval_templates(
        main_repo=tmp_path,
        approval_packet=packet,
        out_dir=out_dir,
    )
    monkeypatch.setattr(
        "tools.community_release.verify_manual_release_approvals._git_head",
        lambda repo: HEAD,
    )

    report = verify_manual_release_approvals(
        main_repo=tmp_path,
        approval_dir=out_dir,
    )

    assert report["status"] == "failed"
    assert report["approved_count"] == 0
    assert report["failed_count"] == len(APPROVAL_SPECS)
    findings = [
        finding["rule"]
        for item in report["approvals"]
        for finding in item["findings"]
    ]
    assert "status-not-approved" in findings
    assert "approved-by-missing" in findings
    assert "approved-at-not-utc-text" in findings


def test_template_writer_cli_writes_manifest(tmp_path: Path, monkeypatch) -> None:
    _patch_head(monkeypatch)
    packet = _write_packet(tmp_path)
    out_dir = tmp_path / "outputs" / "templates"

    assert (
        templates_main(
            [
                "--main-repo",
                str(tmp_path),
                "--approval-packet",
                str(packet),
                "--out-dir",
                str(out_dir),
            ]
        )
        == 0
    )

    manifest = json.loads((out_dir / "template-pack-manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "templates_written"
    assert manifest["template_status"] == TEMPLATE_STATUS
