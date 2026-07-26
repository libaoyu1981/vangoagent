from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import stat
import sys
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "scripts" / "deploy" / "ops" / "lib"
sys.path.insert(0, str(LIB))
RESTORE_PATH = LIB / "local_test_baseline_restore.py"
SPEC = importlib.util.spec_from_file_location("local_test_baseline_restore", RESTORE_PATH)
assert SPEC is not None and SPEC.loader is not None
RESTORE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = RESTORE
SPEC.loader.exec_module(RESTORE)
CONTRACT = RESTORE.contract

CUTOVER_ID = "vango-prod-20260718T010203Z"
EXACT_SHA = "b" * 40


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _secure_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    path.chmod(0o600)


def _secure_json(path: Path, value: object) -> None:
    _secure_text(path, json.dumps(value, sort_keys=True) + "\n")


def _build_inputs(tmp_path: Path, *, execute: bool = True) -> Namespace:
    package = tmp_path / "package"
    package.mkdir()
    artifact_paths = [
        *[f"postgres/{database}.dump" for database in CONTRACT.POSTGRES_DATABASES],
        "mysql/ruoyi_vue_pro.sql",
        *[f"agent/sqlite/{name}" for name in CONTRACT.SQLITE_NAMES],
        "agent/files/asset-a.bin",
        "agent/files/asset-b.bin",
    ]
    artifacts: list[dict[str, object]] = []
    for index, relative in enumerate(artifact_paths):
        path = package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"artifact-{index}\n".encode())
        artifacts.append(
            {"path": relative, "bytes": path.stat().st_size, "sha256": _sha(path)}
        )
    manifest = {
        "schema": CONTRACT.MANIFEST_SCHEMA,
        "package_type": CONTRACT.MANIFEST_TYPE,
        "cutover_id": CUTOVER_ID,
        "exact_sha": EXACT_SHA,
        "source_kind": CONTRACT.SOURCE_KIND,
        "scan": {"status": "waived_by_data_owner", "evidence_artifact": None},
        "targets": {
            "postgresql": [
                {
                    "database": database,
                    "artifact": f"postgres/{database}.dump",
                    "expected_table_count": CONTRACT.POSTGRES_TABLES[database],
                    "expected_row_count": CONTRACT.POSTGRES_ROWS[database],
                    "expected_view_count": CONTRACT.POSTGRES_VIEWS[database],
                    "expected_function_count": CONTRACT.POSTGRES_FUNCTIONS[database],
                    "expected_table_identity_sha256": (
                        {"biaonew": "5", "yanchang": "6", "jianyan": "7"}[database]
                        * 64
                    ),
                }
                for database in CONTRACT.POSTGRES_DATABASES
            ],
            "mysql": [
                {
                    "database": CONTRACT.MYSQL_DATABASE,
                    "artifact": "mysql/ruoyi_vue_pro.sql",
                    "expected_table_count": CONTRACT.MYSQL_TABLES,
                    "expected_row_count": CONTRACT.MYSQL_ROWS,
                    "expected_table_identity_sha256": "8" * 64,
                }
            ],
            "agent": {
                "sqlite": [
                    {
                        "name": name,
                        "artifact": f"agent/sqlite/{name}",
                        "expected_table_count": CONTRACT.SQLITE_COUNTS[name][0],
                        "expected_row_count": CONTRACT.SQLITE_COUNTS[name][1],
                    }
                    for name in CONTRACT.SQLITE_NAMES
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
    _secure_json(manifest_path, manifest)

    waiver = tmp_path / "waiver.env"
    _secure_text(
        waiver,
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
    compose = tmp_path / "compose.yml"
    _secure_text(compose, "name: test\nservices: {}\n")
    env_file = tmp_path / "production.env"
    _secure_text(
        env_file,
        "\n".join(
            (
                f"VANGO_RELEASE_SHA={EXACT_SHA}",
                "POSTGRES_USER=vangoagent_owner",
                "BIAO_PG_DSN=postgresql://vangoagent_app:secret@postgres:5432/biaonew",
                "YANCHANG_PG_DSN=postgresql://vangoagent_app:secret@postgres:5432/yanchang",
                "YUDAO_MYSQL_DATABASE=ruoyi_vue_pro",
                "YUDAO_MYSQL_USER=vangoagent_yudao",
            )
        )
        + "\n",
    )
    maintenance = tmp_path / "maintenance" / "enabled"
    _secure_text(maintenance, "reason=restore\n")
    risk = tmp_path / "risk.json"
    _secure_json(
        risk,
        {
            "schema": RESTORE.RISK_SCHEMA,
            "kind": RESTORE.RISK_KIND,
            "cutover_id": CUTOVER_ID,
            "source_kind": CONTRACT.SOURCE_KIND,
            "data_scan_status": RESTORE.RISK_EXCEPTION,
            "offsite_backup_cos_status": RESTORE.RISK_EXCEPTION,
            "approved_by": "data-owner",
            "approved_at": "2026-07-18T01:00:00Z",
        },
    )
    approval = tmp_path / "approval.json"
    _secure_json(
        approval,
        {
            "schema": RESTORE.APPROVAL_SCHEMA,
            "kind": RESTORE.APPROVAL_KIND,
            "cutover_id": CUTOVER_ID,
            "exact_sha": EXACT_SHA,
            "source_kind": CONTRACT.SOURCE_KIND,
            "manifest_sha256": _sha(manifest_path),
            "compose_sha256": _sha(compose),
            "env_file_sha256": _sha(env_file),
            "maintenance_marker_sha256": _sha(maintenance),
            "execute_approved": True,
            "maintenance_approved": True,
            "scan_status": "waived_by_data_owner",
            "risk_acceptance_sha256": _sha(risk),
            "approved_by": "release-owner",
            "approved_at": "2026-07-18T01:02:00Z",
        },
    )
    return Namespace(
        manifest=str(manifest_path),
        package_root=str(package),
        cutover_id=CUTOVER_ID,
        exact_sha=EXACT_SHA,
        compose=str(compose),
        env_file=str(env_file),
        maintenance_marker=str(maintenance),
        data_scan_waiver=str(waiver),
        approval_file=str(approval) if execute else None,
        risk_acceptance=str(risk) if execute else None,
        evidence_dir=str(tmp_path / "evidence") if execute else None,
        execute=execute,
    )


def _valid_toc() -> str:
    lines = ["1; 1259 100 TABLE public sample owner"]
    number = 2
    for name in RESTORE.PG_BRIDGE_VIEWS:
        lines.append(f"{number}; 1259 {number} VIEW bidhub_bridge {name} owner")
        number += 1
    for identity in RESTORE.PG_BRIDGE_FUNCTIONS:
        lines.append(f"{number}; 1255 {number} FUNCTION bidhub_bridge {identity} owner")
        number += 1
    return "\n".join(lines)


def _report(approved: object) -> dict[str, object]:
    return {
        "schema": CONTRACT.REPORT_SCHEMA,
        "kind": CONTRACT.REPORT_KIND,
        "status": "completed",
        "cutover_id": CUTOVER_ID,
        "exact_sha": EXACT_SHA,
        "source_kind": CONTRACT.SOURCE_KIND,
        "baseline_manifest_sha256": approved.manifest_sha256,
        "scan_status": approved.scan_status,
        "targets_new_and_empty_before_restore": True,
        "started_at": "2026-07-18T01:03:00Z",
        "completed_at": "2026-07-18T01:04:00Z",
        "postgresql": [
            {
                "database": database,
                "import_role": f"vango_restore_{index}",
                "status": "restored_and_verified",
                "actual_table_count": CONTRACT.POSTGRES_TABLES[database],
                "actual_row_count": CONTRACT.POSTGRES_ROWS[database],
                "actual_view_count": CONTRACT.POSTGRES_VIEWS[database],
                "actual_function_count": CONTRACT.POSTGRES_FUNCTIONS[database],
                "actual_table_identity_sha256": (
                    {"biaonew": "5", "yanchang": "6", "jianyan": "7"}[database]
                    * 64
                ),
            }
            for index, database in enumerate(CONTRACT.POSTGRES_DATABASES)
        ],
        "mysql": {
            "database": CONTRACT.MYSQL_DATABASE,
            "status": "restored_and_verified",
            "temporary_importer_removed": True,
            "actual_table_count": CONTRACT.MYSQL_TABLES,
            "actual_row_count": CONTRACT.MYSQL_ROWS,
            "actual_table_identity_sha256": "8" * 64,
        },
        "agent": {
            "status": "restored_and_verified",
            "sqlite": [
                {
                    "name": name,
                    "actual_table_count": CONTRACT.SQLITE_COUNTS[name][0],
                    "actual_row_count": CONTRACT.SQLITE_COUNTS[name][1],
                }
                for name in CONTRACT.ACTIVE_SQLITE_NAMES
            ],
            "files": list(approved.file_targets),
        },
        "historical_audit": CONTRACT.HISTORICAL_AUDIT_STATUS,
        "historical_audit_evidence": {
            "archive_path": (
                f"/opt/vangoagent/shared/archive/{CUTOVER_ID}/agent/audit.db"
            ),
            "artifact_sha256": next(
                row["sha256"]
                for row in approved.manifest["artifacts"]
                if row["path"] == "agent/sqlite/audit.db"
            ),
            "actual_table_count": CONTRACT.SQLITE_COUNTS["audit.db"][0],
            "actual_row_count": CONTRACT.SQLITE_COUNTS["audit.db"][1],
            "last_record_hash_sha256": "d" * 64,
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
            *[f"agent-sqlite:{name}" for name in CONTRACT.ACTIVE_SQLITE_NAMES],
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


def test_lowercase_json_approval_and_exact_scope_pass(tmp_path: Path) -> None:
    approved = RESTORE.validate_inputs(_build_inputs(tmp_path))
    assert approved.file_targets == ("files/asset-a.bin", "files/asset-b.bin")
    assert approved.scan_status == "waived_by_data_owner"


def test_approval_extra_key_fails_closed(tmp_path: Path) -> None:
    args = _build_inputs(tmp_path)
    path = Path(args.approval_file)
    value = json.loads(path.read_text(encoding="utf-8"))
    value["RESTORE_APPROVED"] = True
    _secure_json(path, value)
    with pytest.raises(CONTRACT.ValidationError, match="keys"):
        RESTORE.validate_inputs(args)


def test_dry_run_does_not_require_mutation_approval(tmp_path: Path) -> None:
    approved = RESTORE.validate_inputs(_build_inputs(tmp_path, execute=False))
    assert approved.manifest["source_kind"] == CONTRACT.SOURCE_KIND


def test_pg_toc_locks_exact_bridge_identities() -> None:
    entries, extensions, identity = RESTORE.validate_pg_toc(_valid_toc(), "biaonew")
    assert entries == 11
    assert extensions == ()
    assert identity == RESTORE.identity_sha256(["public.sample"])
    incomplete = _valid_toc().replace(
        "2; 1259 2 VIEW bidhub_bridge bid_organization owner\n", ""
    )
    with pytest.raises(RESTORE.RestoreError, match="bridge object identity"):
        RESTORE.validate_pg_toc(incomplete, "biaonew")


def test_pg_toc_rejects_bridge_objects_in_other_database() -> None:
    with pytest.raises(RESTORE.RestoreError, match="only approved in biaonew"):
        RESTORE.validate_pg_toc(_valid_toc(), "yanchang")


def test_mysql_allowlist_ignores_data_strings_but_rejects_capabilities(
    tmp_path: Path,
) -> None:
    safe = tmp_path / "safe.sql"
    safe.write_text(
        "CREATE TABLE `demo` (`value` text) ENGINE=InnoDB;\n"
        "INSERT INTO `demo` VALUES ('DROP DATABASE `other`; CREATE USER x');\n",
        encoding="utf-8",
    )
    statements, identity = RESTORE.validate_mysql_dump(safe)
    assert statements == 2
    assert identity == RESTORE.identity_sha256(["ruoyi_vue_pro.demo"])
    unsafe = tmp_path / "unsafe.sql"
    unsafe.write_text("CREATE USER attacker IDENTIFIED BY 'x';\n", encoding="utf-8")
    with pytest.raises(RESTORE.RestoreError, match="canonical CREATE TABLE/INSERT"):
        RESTORE.validate_mysql_dump(unsafe)


def test_mysql_cross_database_qualifier_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "cross.sql"
    path.write_text("INSERT INTO `other`.`demo` VALUES (1);\n", encoding="utf-8")
    with pytest.raises(RESTORE.RestoreError, match="canonical CREATE TABLE/INSERT"):
        RESTORE.validate_mysql_dump(path)


@pytest.mark.parametrize(
    "sql",
    [
        "SET NAMES utf8mb4;",
        "USE `ruoyi_vue_pro`;",
        "DROP TABLE `demo`;",
        "ALTER TABLE `demo` ADD COLUMN x int;",
        "-- external comment\nCREATE TABLE `demo` (`id` int) ENGINE=InnoDB;",
        "# external comment\nCREATE TABLE `demo` (`id` int) ENGINE=InnoDB;",
        "/* external */ CREATE TABLE `demo` (`id` int) ENGINE=InnoDB;",
        'CREATE TABLE "demo" (`id` int) ENGINE=InnoDB;',
        "CREATE TABLE `demo` (`id` int) ENGINE=FEDERATED;",
        "CREATE TABLE `demo` (`id` int) ENGINE=InnoDB DATA DIRECTORY='/tmp';",
        "CREATE TABLE `demo` (`id` int) ENGINE=InnoDB INDEX DIRECTORY='/tmp';",
        "CREATE TABLE `demo` (`id` int) ENGINE=InnoDB SQL_MODE='ANSI';",
        "CREATE TABLE `demo` (`id` int) AS SELECT 1;",
        "CREATE TABLE `demo` (`id` int DEFAULT (SLEEP(1))) ENGINE=InnoDB;",
        "CREATE TABLE `demo` (`id` int) ENGINE=InnoDB; INSERT INTO `demo` VALUES (SLEEP(1));",
    ],
)
def test_mysql_parser_rejects_noncanonical_or_executable_surface(
    tmp_path: Path, sql: str
) -> None:
    path = tmp_path / "unsafe.sql"
    path.write_text(sql, encoding="utf-8")
    with pytest.raises(RESTORE.RestoreError):
        RESTORE.validate_mysql_dump(path)


def test_mysql_parser_is_size_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "oversized.sql"
    path.write_text("CREATE TABLE `x` (`id` int) ENGINE=InnoDB;", encoding="utf-8")
    monkeypatch.setattr(RESTORE, "MAX_MYSQL_DUMP_BYTES", 8)
    with pytest.raises(RESTORE.RestoreError, match="size"):
        RESTORE.validate_mysql_dump(path)


def test_execute_runtime_rejects_direct_non_linux_invocation_before_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(RESTORE.sys, "platform", "win32")
    args = Namespace(exact_sha=EXACT_SHA, cutover_id=CUTOVER_ID)
    with pytest.raises(RESTORE.RestoreError, match="Linux-only"):
        RESTORE.enforce_execute_runtime(args)


def test_uploaded_package_metadata_requires_root_0600_regular_single_link() -> None:
    good = SimpleNamespace(
        st_mode=stat.S_IFREG | 0o600,
        st_uid=0,
        st_gid=0,
        st_nlink=1,
    )
    RESTORE._require_root_owned_upload_file(good, "good")
    for field, value in (("st_uid", 1000), ("st_mode", stat.S_IFREG | 0o640), ("st_nlink", 2)):
        unsafe = SimpleNamespace(**vars(good))
        setattr(unsafe, field, value)
        with pytest.raises(RESTORE.RestoreError):
            RESTORE._require_root_owned_upload_file(unsafe, "unsafe")


def test_progress_evidence_preserves_committed_and_partial_targets(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    progress = RESTORE.ProgressEvidence(evidence, CUTOVER_ID, EXACT_SHA)
    progress.begin("postgresql:biaonew")
    progress.commit("postgresql:biaonew")
    progress.begin("mysql:ruoyi_vue_pro")
    progress.mark_failed("restore-mysql")
    value = json.loads(progress.path.read_text(encoding="utf-8"))
    assert value["status"] == "failed"
    assert value["committed_targets"] == ["postgresql:biaonew"]
    assert value["partial_targets"] == ["mysql:ruoyi_vue_pro"]
    if os.name != "nt":
        assert stat.S_IMODE(progress.path.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    ("service", "database"),
    (("yudao-mysql", "ruoyi_vue_pro"), ("ragflow-mysql", "rag_flow")),
)
def test_mysql_root_query_uses_container_scoped_root_secret(
    service: str, database: str
) -> None:
    captured: dict[str, object] = {}

    def compose_exec(*args: object, **kwargs: object) -> str:
        captured["args"] = args
        captured["kwargs"] = kwargs
        return "1\n"

    executor = object.__new__(RESTORE.RestoreExecutor)
    executor.compose = SimpleNamespace(exec=compose_exec)

    assert executor.mysql_root_query(service, database, "SELECT 1;") == "1\n"
    command = captured["args"]
    assert isinstance(command, tuple)
    assert command[0] == service
    shell_command = command[3]
    assert isinstance(shell_command, str)
    assert 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD"' in shell_command
    assert "RAGFLOW_MYSQL_ROOT_PASSWORD" not in shell_command


def test_mysql_restore_reports_cleanup_failure_without_hiding_import_failure(
    tmp_path: Path,
) -> None:
    class Progress:
        def __init__(self) -> None:
            self.stage = ""

        def set_stage(self, stage: str) -> None:
            self.stage = stage

        def begin(self, _target: str) -> None:
            return None

        def mark_failed(self, stage: str) -> None:
            self.stage = stage

    compose_calls = 0

    def compose_exec(*args: object, **_kwargs: object) -> str:
        nonlocal compose_calls
        compose_calls += 1
        command = args[1]
        if command == "mysql":
            raise RESTORE.RestoreError("synthetic import failure")
        if command == "rm":
            raise RESTORE.RestoreError("synthetic secret-file cleanup failure")
        return ""

    root_script_calls = 0

    def mysql_root_script(_sql: str) -> None:
        nonlocal root_script_calls
        root_script_calls += 1
        if root_script_calls == 2:
            raise RESTORE.RestoreError("synthetic importer cleanup failure")

    executor = object.__new__(RESTORE.RestoreExecutor)
    executor.progress = Progress()
    executor.mysql_import_user = "vango_restore_test"
    executor.mysql_password_file = "/tmp/vango-restore-test.cnf"
    executor.compose = SimpleNamespace(exec=compose_exec)
    executor.mysql_root_script = mysql_root_script
    executor.artifact = lambda _relative: tmp_path / "ruoyi_vue_pro.sql"
    executor.approved = SimpleNamespace(
        manifest={
            "targets": {
                "mysql": [
                    {
                        "artifact": "mysql/ruoyi_vue_pro.sql",
                        "expected_table_count": CONTRACT.MYSQL_TABLES,
                        "expected_row_count": CONTRACT.MYSQL_ROWS,
                        "expected_table_identity_sha256": "a" * 64,
                    }
                ]
            }
        }
    )

    with pytest.raises(
        RESTORE.RestoreError,
        match="synthetic import failure; temporary MySQL importer cleanup was incomplete",
    ) as raised:
        executor.restore_mysql()

    assert isinstance(raised.value.__cause__, RESTORE.RestoreError)
    assert str(raised.value.__cause__) == "synthetic import failure"
    assert executor.progress.stage == "restore-mysql-cleanup-incomplete"
    assert compose_calls == 3


def test_sqlite_census_counts_all_noninternal_tables(tmp_path: Path) -> None:
    path = tmp_path / "sample.db"
    connection = __import__("sqlite3").connect(path)
    connection.executescript(
        "CREATE TABLE one(id INTEGER);"
        "CREATE TABLE two(id INTEGER);"
        "INSERT INTO one VALUES(1),(2);"
        "INSERT INTO two VALUES(1);"
    )
    connection.close()
    assert RESTORE.sqlite_census(path) == (2, 3)


def test_report_is_validated_before_completion_is_emitted(tmp_path: Path) -> None:
    args = _build_inputs(tmp_path)
    approved = RESTORE.validate_inputs(args)
    report = _report(approved)
    report["postgresql"][0]["actual_view_count"] = 7
    evidence = tmp_path / "bad-evidence"
    with pytest.raises(CONTRACT.ValidationError, match="PostgreSQL counts mismatch"):
        RESTORE.write_restore_evidence(
            evidence_dir=evidence,
            report=report,
            manifest=approved.manifest,
            cutover_id=CUTOVER_ID,
            exact_sha=EXACT_SHA,
            manifest_sha256=approved.manifest_sha256,
            scan_status=approved.scan_status,
        )
    assert not (evidence / "restore-completed.env").exists()


def test_valid_report_and_completion_are_contract_compatible(tmp_path: Path) -> None:
    args = _build_inputs(tmp_path)
    approved = RESTORE.validate_inputs(args)
    evidence = tmp_path / "good-evidence"
    report_path, completion_path = RESTORE.write_restore_evidence(
        evidence_dir=evidence,
        report=_report(approved),
        manifest=approved.manifest,
        cutover_id=CUTOVER_ID,
        exact_sha=EXACT_SHA,
        manifest_sha256=approved.manifest_sha256,
        scan_status=approved.scan_status,
    )
    CONTRACT.validate_completion(
        completion_path=completion_path,
        cutover_id=CUTOVER_ID,
        exact_sha=EXACT_SHA,
        manifest_sha256=approved.manifest_sha256,
        report_sha256=_sha(report_path),
        scan_status=approved.scan_status,
    )


def test_wrapper_is_dry_run_first_and_never_deletes_data() -> None:
    script = (
        ROOT / "scripts" / "deploy" / "ops" / "restore-local-test-baseline.sh"
    ).read_text(encoding="utf-8")
    assert 'execute="false"' in script
    assert "--execute requires --approval" in script
    assert 'exec 9>"${lock_dir}/cutover.lock"' in script
    assert "--lock-fd 9" in script
    assert "/opt/vangoagent/src/<exact-sha>" in script
    assert "/opt/vangoagent/data/staging/<cutover-id>" in script
    assert "restore-completed.env" in script
    assert "COMPLETION_EMITTED=false" in script
    assert "DATA_OR_VOLUMES_DELETED=false" in script
    assert "down -v" not in script
    assert "rm -rf" not in script


def test_agent_copy_contract_has_no_symlink_and_exact_ownership_checks() -> None:
    source = RESTORE_PATH.read_text(encoding="utf-8")
    assert "os.O_NOFOLLOW" in source
    assert "os.fchown" in source
    assert "(10001, 10001)" in source
    assert "verify_owned_tree" in source
    assert "metadata.st_nlink != 1" in source
    assert "/opt/vangoagent/shared/archive" in source
    assert "historical_audit_last_hash_summary" in source
    assert "historical_audit_last_hash_summary(target)" in source
    assert 'if row["name"] != "audit.db"' in source
    assert "PENDING_INITIALIZATION_ON_FIRST_AGENT_START" in source


def test_atomic_directory_publish_and_snapshot_contract_is_explicit() -> None:
    source = RESTORE_PATH.read_text(encoding="utf-8")
    assert "snapshot_uploaded_package" in source
    assert "_open_upload_file_beneath" in source
    assert "os.O_NOFOLLOW" in source
    assert "ATTEMPT_ROOT" in source
    assert "RENAME_EXCHANGE" in source
    assert "RENAME_NOREPLACE" in source
    assert "self.renameat2(staging, self.agent_data_dir, RENAME_EXCHANGE)" in source
    assert "self.renameat2(staging, cutover_root, RENAME_NOREPLACE)" in source
    assert "staging = self.agent_data_dir.parent" in source
    assert "committed_targets" in source
    assert "partial_targets" in source
