from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tools.community_release.build_release_compliance_dossier import (
    BUSINESS_BODY,
    PROMPT_BODY,
    SENTINEL,
    SQL_BODY,
    TOKEN_BODY,
    ComplianceDossierError,
    build_release_compliance_dossier,
    main as dossier_main,
)


LEGAL_FILES = (
    "LICENSE",
    "NOTICE",
    "COMMERCIAL-USE.md",
    "TRADEMARKS.md",
    "SECURITY.md",
    "CONTRIBUTING.md",
)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _write_sbom(path: Path, name: str) -> None:
    _write(
        path,
        json.dumps(
            {
                "bomFormat": "CycloneDX",
                "specVersion": "1.5",
                "metadata": {"component": {"name": name, "type": "application"}},
                "components": [{"type": "library", "name": f"{name}-dep"}],
            },
            sort_keys=True,
        ),
    )


def _write_sbom_provenance(candidate: Path, *, source_head: str = "a" * 40) -> None:
    manifest_path = candidate / "release" / "COMMUNITY-EXPORT-MANIFEST.json"
    manifest_sha256 = _sha256_file(manifest_path)
    items = {}
    for relative in ("sbom/python.cdx.json", "sbom/node.cdx.json", "sbom/jvm.cdx.json"):
        items[relative] = {
            "source_head": source_head,
            "export_manifest_sha256": manifest_sha256,
            "sha256": _sha256_file(candidate / relative),
            "generator": "pytest",
            "generated_at_utc": "2026-07-27T00:00:00Z",
        }
    _write(
        candidate / "release" / "SBOM-PROVENANCE.json",
        json.dumps(
            {
                "schema_version": "community-sbom-provenance-v1",
                "source_head": source_head,
                "export_manifest_sha256": manifest_sha256,
                "generator": "pytest-carry-forward-review",
                "generated_at_utc": "2026-07-27T00:00:00Z",
                "items": items,
            },
            sort_keys=True,
        ),
    )


def _candidate(root: Path) -> Path:
    candidate = root / "candidate"
    for name in LEGAL_FILES:
        _write(candidate / name, f"Approved {name} text\n")
    _write(candidate / "THIRD-PARTY-NOTICES" / "README.md", "Approved notices\n")
    _write_sbom(candidate / "sbom" / "python.cdx.json", "python")
    _write_sbom(candidate / "sbom" / "node.cdx.json", "node")
    _write_sbom(candidate / "sbom" / "jvm.cdx.json", "jvm")
    _write(
        candidate / "release" / "COMMUNITY-EXPORT-MANIFEST.json",
        json.dumps(
            {
                "schema_version": "community-export-manifest-v1",
                "source_head": "a" * 40,
                "included_count": 10,
                "excluded_count": 3,
            },
            sort_keys=True,
        ),
    )
    _write_sbom_provenance(candidate)
    _write(candidate / "README.md", "Community candidate\n")
    return candidate


def _approved_manual_gate(path: Path, *, head: str = "a" * 40) -> Path:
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


def test_release_compliance_dossier_passes_automated_gate_but_keeps_manual_no_go(
    tmp_path: Path,
) -> None:
    main_repo = tmp_path / "main"
    community_repo = tmp_path / "community"
    main_repo.mkdir()
    community_repo.mkdir()
    candidate = _candidate(tmp_path / "outside")

    report = build_release_compliance_dossier(
        candidate,
        main_repo=main_repo,
        community_repo=community_repo,
        work_dir=tmp_path / "work",
    )

    assert report["status"] == "passed"
    assert report["automated_gate"] == "passed"
    assert report["release_go"] is False
    assert report["main_head"] == "a" * 40
    assert report["git"]["main_repo"]["head"] == "a" * 40
    assert report["candidate"]["source_head"] == "a" * 40
    assert report["export_manifest"]["source_head"] == "a" * 40
    assert report["manual_approval_gate"]["status"] == "pending"
    assert report["public_tree"]["status"] == "passed"
    assert report["release_metadata"]["sbom"]["all_valid"] is True
    assert report["release_metadata"]["sbom_provenance"]["valid"] is True
    assert (
        report["release_metadata"]["sbom_provenance"]["generator"]
        == "pytest-carry-forward-review"
    )
    assert (
        report["release_metadata"]["sbom_provenance"]["generated_at_utc"]
        == "2026-07-27T00:00:00Z"
    )
    assert report["secret_privacy_scan"]["blocking_count"] == 0
    assert report["source_package"]["sha256"].startswith("sha256:")


def test_release_compliance_dossier_consumes_approved_manual_gate(
    tmp_path: Path,
) -> None:
    main_repo = tmp_path / "main"
    community_repo = tmp_path / "community"
    main_repo.mkdir()
    community_repo.mkdir()
    candidate = _candidate(tmp_path / "outside")
    manual_gate = _approved_manual_gate(tmp_path / "manual-approval-gate.json")

    report = build_release_compliance_dossier(
        candidate,
        main_repo=main_repo,
        community_repo=community_repo,
        work_dir=tmp_path / "work",
        manual_approval_gate=manual_gate,
    )

    assert report["status"] == "passed"
    assert report["automated_gate"] == "passed"
    assert report["manual_approval_gate"]["status"] == "approved"
    assert report["release_go"] is True
    assert report["remaining_no_go"] == []


def test_release_compliance_dossier_fails_closed_for_missing_release_metadata(
    tmp_path: Path,
) -> None:
    main_repo = tmp_path / "main"
    community_repo = tmp_path / "community"
    main_repo.mkdir()
    community_repo.mkdir()
    candidate = _candidate(tmp_path / "outside")
    (candidate / "sbom" / "node.cdx.json").unlink()

    report = build_release_compliance_dossier(
        candidate,
        main_repo=main_repo,
        community_repo=community_repo,
        work_dir=tmp_path / "work",
    )

    assert report["status"] == "failed"
    assert report["automated_gate"] == "failed"
    assert any(
        item["rule"] == "missing-release-metadata"
        and item["path"] == "sbom/node.cdx.json"
        for item in report["public_tree"]["findings"]
    )


def test_release_compliance_dossier_fails_closed_for_stale_sbom_provenance(
    tmp_path: Path,
) -> None:
    main_repo = tmp_path / "main"
    community_repo = tmp_path / "community"
    main_repo.mkdir()
    community_repo.mkdir()
    candidate = _candidate(tmp_path / "outside")
    provenance = json.loads(
        (candidate / "release" / "SBOM-PROVENANCE.json").read_text(encoding="utf-8")
    )
    provenance["items"]["sbom/jvm.cdx.json"]["sha256"] = "sha256:" + ("0" * 64)
    _write(
        candidate / "release" / "SBOM-PROVENANCE.json",
        json.dumps(provenance, sort_keys=True),
    )

    report = build_release_compliance_dossier(
        candidate,
        main_repo=main_repo,
        community_repo=community_repo,
        work_dir=tmp_path / "work",
    )

    assert report["status"] == "failed"
    assert report["release_metadata"]["sbom_provenance"]["valid"] is False
    assert any(
        item["rule"] == "sbom-provenance-item-hash-mismatch"
        and item["path"] == "sbom/jvm.cdx.json"
        for item in report["release_metadata"]["sbom_provenance"]["findings"]
    )


def test_release_compliance_dossier_blocks_raw_dsn_outside_tests(
    tmp_path: Path,
) -> None:
    main_repo = tmp_path / "main"
    community_repo = tmp_path / "community"
    main_repo.mkdir()
    community_repo.mkdir()
    candidate = _candidate(tmp_path / "outside")
    _write(
        candidate / "config" / "unsafe.txt",
        "postgresql://alice:secret@example.invalid/vangoagent_pytest\n",
    )

    report = build_release_compliance_dossier(
        candidate,
        main_repo=main_repo,
        community_repo=community_repo,
        work_dir=tmp_path / "work",
    )

    assert report["status"] == "failed"
    assert any(
        item["rule"] == "raw-postgres-dsn-with-password"
        and item["path"] == "config/unsafe.txt"
        for item in report["secret_privacy_scan"]["blocking_findings"]
    )


def test_release_compliance_dossier_rejects_candidate_inside_authority_repos(
    tmp_path: Path,
) -> None:
    main_repo = tmp_path / "main"
    community_repo = tmp_path / "community"
    main_repo.mkdir()
    community_repo.mkdir()
    candidate = _candidate(main_repo / "candidate")

    with pytest.raises(ComplianceDossierError, match="outside the main repository"):
        build_release_compliance_dossier(
            candidate,
            main_repo=main_repo,
            community_repo=community_repo,
            work_dir=tmp_path / "work",
        )


def test_release_compliance_dossier_cli_writes_report(tmp_path: Path) -> None:
    main_repo = tmp_path / "main"
    community_repo = tmp_path / "community"
    main_repo.mkdir()
    community_repo.mkdir()
    candidate = _candidate(tmp_path / "outside")
    work_dir = tmp_path / "work"
    report_path = work_dir / "dossier.json"

    assert (
        dossier_main(
            [
                "--candidate",
                str(candidate),
                "--main-repo",
                str(main_repo),
                "--community-repo",
                str(community_repo),
                "--work-dir",
                str(work_dir),
                "--report-out",
                str(report_path),
            ]
        )
        == 0
    )

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["status"] == "passed"
    assert report["release_go"] is False


def test_release_compliance_dossier_report_does_not_leak_sensitive_body_text(
    tmp_path: Path,
) -> None:
    main_repo = tmp_path / "main"
    community_repo = tmp_path / "community"
    main_repo.mkdir()
    community_repo.mkdir()
    candidate = _candidate(tmp_path / "outside")

    report = build_release_compliance_dossier(
        candidate,
        main_repo=main_repo,
        community_repo=community_repo,
        work_dir=tmp_path / "work",
    )
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)

    for value in (SENTINEL, PROMPT_BODY, TOKEN_BODY, SQL_BODY, BUSINESS_BODY):
        assert value not in encoded
