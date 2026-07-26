from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from argparse import Namespace
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
VALIDATOR_PATH = (
    ROOT / "scripts" / "deploy" / "ops" / "lib" / "local_test_baseline_validation.py"
)
SPEC = importlib.util.spec_from_file_location("local_test_baseline_validation", VALIDATOR_PATH)
assert SPEC is not None and SPEC.loader is not None
LOCAL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(LOCAL)

CUTOVER_ID = "vango-prod-20260718T010203Z"
EXACT_SHA = "a" * 40


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _secure_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)


def _json_write(path: Path, value: object) -> None:
    _secure_write(path, json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n")


def _build_case(tmp_path: Path) -> Namespace:
    package = tmp_path / "package"
    evidence = tmp_path / "evidence"
    package.mkdir()
    evidence.mkdir()

    artifact_paths = [
        "postgres/biaonew.dump",
        "postgres/yanchang.dump",
        "postgres/jianyan.dump",
        "mysql/ruoyi_vue_pro.sql",
        *[f"agent/sqlite/{name}" for name in LOCAL.SQLITE_NAMES],
        "agent/files/asset-a.bin",
        "agent/files/asset-b.bin",
    ]
    artifacts = []
    for index, relative in enumerate(artifact_paths):
        path = package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"artifact-{index}\n".encode())
        artifacts.append({"path": relative, "bytes": path.stat().st_size, "sha256": _sha(path)})

    manifest = {
        "schema": LOCAL.MANIFEST_SCHEMA,
        "package_type": LOCAL.MANIFEST_TYPE,
        "cutover_id": CUTOVER_ID,
        "exact_sha": EXACT_SHA,
        "source_kind": LOCAL.SOURCE_KIND,
        "scan": {"status": "waived_by_data_owner", "evidence_artifact": None},
        "targets": {
            "postgresql": [
                {
                    "database": database,
                    "artifact": f"postgres/{database}.dump",
                    "expected_table_count": LOCAL.POSTGRES_TABLES[database],
                    "expected_row_count": LOCAL.POSTGRES_ROWS[database],
                    "expected_view_count": LOCAL.POSTGRES_VIEWS[database],
                    "expected_function_count": LOCAL.POSTGRES_FUNCTIONS[database],
                    "expected_table_identity_sha256": (
                        {"biaonew": "1", "yanchang": "2", "jianyan": "3"}[database]
                        * 64
                    ),
                }
                for database in LOCAL.POSTGRES_DATABASES
            ],
            "mysql": [
                {
                    "database": LOCAL.MYSQL_DATABASE,
                    "artifact": "mysql/ruoyi_vue_pro.sql",
                    "expected_table_count": LOCAL.MYSQL_TABLES,
                    "expected_row_count": LOCAL.MYSQL_ROWS,
                    "expected_table_identity_sha256": "4" * 64,
                }
            ],
            "agent": {
                "sqlite": [
                    {
                        "name": name,
                        "artifact": f"agent/sqlite/{name}",
                        "expected_table_count": LOCAL.SQLITE_COUNTS[name][0],
                        "expected_row_count": LOCAL.SQLITE_COUNTS[name][1],
                    }
                    for name in LOCAL.SQLITE_NAMES
                ],
                "files": [
                    {
                        "artifact": "agent/files/asset-a.bin",
                        "target": "files/asset-a.bin",
                    },
                    {
                        "artifact": "agent/files/asset-b.bin",
                        "target": "files/asset-b.bin",
                    },
                ],
            },
            "redis": {"mode": "empty", "service": "yudao-redis"},
            "valkey": {"mode": "empty", "service": "ragflow-valkey"},
            "ragflow": {"mode": "not-provided"},
        },
        "artifacts": artifacts,
    }
    manifest_path = package / "local-test-baseline-manifest.json"
    _json_write(manifest_path, manifest)
    manifest_sha = _sha(manifest_path)

    waiver_path = evidence / "data-scan-waiver.env"
    _secure_write(
        waiver_path,
        "\n".join(
            (
                "DATA_SCAN_WAIVER_APPROVED=true",
                f"CUTOVER_ID={CUTOVER_ID}",
                "DATABASES=biaonew,yanchang,jianyan",
                "APPROVED_BY=data-owner",
                "APPROVED_AT=2026-07-18T01:00:00Z",
            )
        )
        + "\n",
    )

    report = {
        "schema": LOCAL.REPORT_SCHEMA,
        "kind": LOCAL.REPORT_KIND,
        "status": "completed",
        "cutover_id": CUTOVER_ID,
        "exact_sha": EXACT_SHA,
        "source_kind": LOCAL.SOURCE_KIND,
        "baseline_manifest_sha256": manifest_sha,
        "scan_status": "waived_by_data_owner",
        "targets_new_and_empty_before_restore": True,
        "started_at": "2026-07-18T01:01:00Z",
        "completed_at": "2026-07-18T01:02:00Z",
        "postgresql": [
            {
                "database": database,
                "import_role": f"vango_restore_{index}",
                "status": "restored_and_verified",
                "actual_table_count": LOCAL.POSTGRES_TABLES[database],
                "actual_row_count": LOCAL.POSTGRES_ROWS[database],
                "actual_view_count": LOCAL.POSTGRES_VIEWS[database],
                "actual_function_count": LOCAL.POSTGRES_FUNCTIONS[database],
                "actual_table_identity_sha256": (
                    {"biaonew": "1", "yanchang": "2", "jianyan": "3"}[database]
                    * 64
                ),
            }
            for index, database in enumerate(LOCAL.POSTGRES_DATABASES)
        ],
        "mysql": {
            "database": LOCAL.MYSQL_DATABASE,
            "status": "restored_and_verified",
            "temporary_importer_removed": True,
            "actual_table_count": LOCAL.MYSQL_TABLES,
            "actual_row_count": LOCAL.MYSQL_ROWS,
            "actual_table_identity_sha256": "4" * 64,
        },
        "agent": {
            "status": "restored_and_verified",
            "sqlite": [
                {
                    "name": name,
                    "actual_table_count": LOCAL.SQLITE_COUNTS[name][0],
                    "actual_row_count": LOCAL.SQLITE_COUNTS[name][1],
                }
                for name in LOCAL.ACTIVE_SQLITE_NAMES
            ],
            "files": ["files/asset-a.bin", "files/asset-b.bin"],
        },
        "historical_audit": LOCAL.HISTORICAL_AUDIT_STATUS,
        "historical_audit_evidence": {
            "archive_path": (
                f"/opt/vangoagent/shared/archive/{CUTOVER_ID}/agent/audit.db"
            ),
            "artifact_sha256": next(
                row["sha256"]
                for row in artifacts
                if row["path"] == "agent/sqlite/audit.db"
            ),
            "actual_table_count": LOCAL.SQLITE_COUNTS["audit.db"][0],
            "actual_row_count": LOCAL.SQLITE_COUNTS["audit.db"][1],
            "last_record_hash_sha256": "c" * 64,
            "chain_verification": "NOT_ASSERTED_KEY_UNAVAILABLE_OR_LEGACY",
        },
        "active_audit": {
            "status": "PENDING_INITIALIZATION_ON_FIRST_AGENT_START",
            "genesis_hash": None,
            "first_event_hash": None,
        },
        "committed_targets": [
            "postgresql:biaonew",
            "postgresql:yanchang",
            "postgresql:jianyan",
            "mysql:ruoyi_vue_pro",
            "historical-audit:audit.db",
            *[f"agent-sqlite:{name}" for name in LOCAL.ACTIVE_SQLITE_NAMES],
            "agent-file:files/asset-a.bin",
            "agent-file:files/asset-b.bin",
            "redis:empty",
            "valkey:empty",
            "ragflow:not-provided",
        ],
        "partial_targets": [],
        "redis": "empty",
        "valkey": "empty",
        "ragflow": "not-provided",
        "secrets_recorded": False,
    }
    report_path = evidence / "restore-report.json"
    _json_write(report_path, report)
    report_sha = _sha(report_path)

    completion_path = evidence / "restore-completed.env"
    _secure_write(
        completion_path,
        "\n".join(
            (
                "RESTORE_COMPLETED=true",
                f"CUTOVER_ID={CUTOVER_ID}",
                f"EXACT_SHA={EXACT_SHA}",
                "SOURCE_KIND=local-test-baseline",
                f"BASELINE_MANIFEST_SHA256={manifest_sha}",
                f"RESTORE_REPORT_SHA256={report_sha}",
                "TARGETS_NEW_AND_EMPTY=true",
                "SCAN_STATUS=waived_by_data_owner",
                "HISTORICAL_AUDIT=ARCHIVED_NOT_ACTIVE",
            )
        )
        + "\n",
    )
    return Namespace(
        manifest=str(manifest_path),
        package_root=str(package),
        cutover_id=CUTOVER_ID,
        exact_sha=EXACT_SHA,
        restore_completion=str(completion_path),
        restore_report=str(report_path),
        data_scan_waiver=str(waiver_path),
    )


def test_strict_local_test_baseline_contract_passes(tmp_path: Path) -> None:
    result = LOCAL.verify(_build_case(tmp_path))

    assert result["ok"] is True
    assert result["scan_status"] == "waived_by_data_owner"
    assert result["artifact_count"] == 14


def test_demo_or_raw_type_cannot_enter_local_test_path(tmp_path: Path) -> None:
    args = _build_case(tmp_path)
    path = Path(args.manifest)
    value = json.loads(path.read_text(encoding="utf-8"))
    value["package_type"] = "demo"
    _json_write(path, value)

    with pytest.raises(LOCAL.ValidationError, match="package_type=local-test-baseline"):
        LOCAL.verify(args)


def test_unlisted_extra_file_fails_closed(tmp_path: Path) -> None:
    args = _build_case(tmp_path)
    (Path(args.package_root) / "unlisted.dump").write_bytes(b"unexpected")

    with pytest.raises(LOCAL.ValidationError, match="file set"):
        LOCAL.verify(args)


def test_artifact_checksum_tamper_fails_closed(tmp_path: Path) -> None:
    args = _build_case(tmp_path)
    (Path(args.package_root) / "postgres" / "biaonew.dump").write_bytes(b"tampered")

    with pytest.raises(LOCAL.ValidationError, match="size mismatch|checksum mismatch"):
        LOCAL.verify(args)


def test_waived_scan_without_external_waiver_fails_closed(tmp_path: Path) -> None:
    args = _build_case(tmp_path)
    args.data_scan_waiver = None

    with pytest.raises(LOCAL.ValidationError, match="requires an external data-owner waiver"):
        LOCAL.verify(args)


def test_unapproved_database_target_fails_closed(tmp_path: Path) -> None:
    args = _build_case(tmp_path)
    path = Path(args.manifest)
    value = json.loads(path.read_text(encoding="utf-8"))
    value["targets"]["postgresql"][0]["database"] = "postgres"
    _json_write(path, value)

    with pytest.raises(LOCAL.ValidationError, match="PostgreSQL target"):
        LOCAL.verify(args)


def test_postgresql_manifest_table_count_mismatch_fails_closed(tmp_path: Path) -> None:
    args = _build_case(tmp_path)
    path = Path(args.manifest)
    value = json.loads(path.read_text(encoding="utf-8"))
    value["targets"]["postgresql"][0]["expected_table_count"] -= 1
    _json_write(path, value)

    with pytest.raises(LOCAL.ValidationError, match="PostgreSQL biaonew expected counts"):
        LOCAL.verify(args)


def test_sqlite_manifest_row_count_mismatch_fails_closed(tmp_path: Path) -> None:
    args = _build_case(tmp_path)
    path = Path(args.manifest)
    value = json.loads(path.read_text(encoding="utf-8"))
    value["targets"]["agent"]["sqlite"][0]["expected_row_count"] -= 1
    _json_write(path, value)

    with pytest.raises(LOCAL.ValidationError, match="Agent SQLite audit.db expected counts"):
        LOCAL.verify(args)


def test_restore_report_and_completion_hash_must_match(tmp_path: Path) -> None:
    args = _build_case(tmp_path)
    report = Path(args.restore_report)
    value = json.loads(report.read_text(encoding="utf-8"))
    value["status"] = "failed"
    _json_write(report, value)

    with pytest.raises(LOCAL.ValidationError, match="restore report status mismatch"):
        LOCAL.verify(args)


def test_restore_report_row_count_mismatch_fails_closed(tmp_path: Path) -> None:
    args = _build_case(tmp_path)
    report = Path(args.restore_report)
    value = json.loads(report.read_text(encoding="utf-8"))
    value["postgresql"][0]["actual_row_count"] -= 1
    _json_write(report, value)

    with pytest.raises(LOCAL.ValidationError, match="PostgreSQL counts mismatch"):
        LOCAL.verify(args)


def test_restore_report_sqlite_count_mismatch_fails_closed(tmp_path: Path) -> None:
    args = _build_case(tmp_path)
    report = Path(args.restore_report)
    value = json.loads(report.read_text(encoding="utf-8"))
    value["agent"]["sqlite"][1]["actual_table_count"] = 0
    _json_write(report, value)

    with pytest.raises(LOCAL.ValidationError, match="Agent SQLite counts mismatch: budget.db"):
        LOCAL.verify(args)


@pytest.mark.parametrize(
    "relative",
    (
        "agent/raw/secret.db",
        "agent/RAW-BASELINE/secret.db",
        "agent/files/bad\x00name",
        "agent/files/bad\x1fname",
        "agent/files/bad\x7fname",
    ),
)
def test_raw_components_and_control_characters_are_forbidden(
    tmp_path: Path, relative: str
) -> None:
    with pytest.raises(LOCAL.ValidationError, match="unsafe artifact path"):
        LOCAL.resolve_artifact(tmp_path, relative)


def test_duplicate_completion_marker_fails_closed(tmp_path: Path) -> None:
    args = _build_case(tmp_path)
    completion = Path(args.restore_completion)
    completion.write_text(
        completion.read_text(encoding="utf-8") + "RESTORE_COMPLETED=true\n",
        encoding="utf-8",
    )
    completion.chmod(0o600)

    with pytest.raises(LOCAL.ValidationError, match="empty or duplicate marker"):
        LOCAL.verify(args)


def test_symlinked_artifact_fails_closed_when_supported(tmp_path: Path) -> None:
    args = _build_case(tmp_path)
    artifact = Path(args.package_root) / "postgres" / "biaonew.dump"
    replacement = tmp_path / "outside.dump"
    replacement.write_bytes(artifact.read_bytes())
    artifact.unlink()
    try:
        artifact.symlink_to(replacement)
    except OSError:
        pytest.skip("symlink creation is unavailable on this host")

    with pytest.raises(LOCAL.ValidationError, match="non-symlink|symlink is forbidden"):
        LOCAL.verify(args)
