from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app.workspaces.state_migration import (
    CHECKPOINT_TABLE,
    OPERATION_TABLE,
    QUARANTINE_TABLE,
    MigrationBinding,
    apply_sqlite_manifest,
    build_sqlite_check_manifest,
    enforce_check_from_manifest,
    main as migration_main,
)


def _binding() -> MigrationBinding:
    return MigrationBinding(
        installation_scope_id="inst-community",
        tenant_id="tenant-a",
        workspace_id="ws-community",
        agent_instance_ids={
            "crm": "agent-crm",
            "erp": "agent-erp",
            "mall": "agent-mall",
        },
    )


def _connect(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    return con


def _create_state_schema(path: Path) -> None:
    with _connect(path) as con:
        con.executescript(
            """
            CREATE TABLE conversations(
                id TEXT,
                tenant_id TEXT,
                user_id TEXT,
                title TEXT,
                project TEXT,
                created_at TEXT,
                updated_at TEXT,
                installation_scope_id TEXT,
                workspace_id TEXT,
                profile_key TEXT,
                agent_instance_id TEXT,
                workspace_version INTEGER,
                agent_instance_version INTEGER,
                PRIMARY KEY(tenant_id, id)
            );
            CREATE TABLE messages(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tenant_id TEXT,
                conversation_id TEXT,
                role TEXT,
                content TEXT,
                meta TEXT,
                created_at TEXT,
                installation_scope_id TEXT,
                workspace_id TEXT,
                project TEXT,
                profile_key TEXT,
                agent_instance_id TEXT,
                workspace_version INTEGER,
                agent_instance_version INTEGER,
                replication_id TEXT
            );
            CREATE TABLE memory(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tenant_id TEXT,
                user_id TEXT,
                project TEXT,
                type TEXT,
                name TEXT,
                content TEXT,
                installation_scope_id TEXT,
                workspace_id TEXT,
                agent_instance_id TEXT,
                workspace_version INTEGER,
                agent_instance_version INTEGER,
                record_id TEXT
            );
            CREATE TABLE run_events(
                event_id TEXT PRIMARY KEY,
                tenant_id TEXT,
                run_id TEXT,
                seq INTEGER,
                project TEXT,
                agent_profile TEXT,
                event_type TEXT,
                payload_json TEXT,
                created_at TEXT,
                hash TEXT,
                installation_scope_id TEXT,
                workspace_id TEXT,
                profile_key TEXT,
                agent_instance_id TEXT,
                workspace_version INTEGER,
                agent_instance_version INTEGER,
                hash_version TEXT,
                hash_body TEXT
            );
            CREATE TABLE audit(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tenant_id TEXT,
                project TEXT,
                hash TEXT,
                scope_kind TEXT,
                installation_scope_id TEXT,
                workspace_id TEXT,
                profile_key TEXT,
                agent_instance_id TEXT,
                workspace_version INTEGER,
                agent_instance_version INTEGER,
                hash_version TEXT
            );
            CREATE TABLE approval_requests(
                approval_id TEXT PRIMARY KEY,
                tenant_id TEXT,
                run_id TEXT,
                user_id TEXT,
                project TEXT,
                tool_name TEXT,
                status TEXT,
                idempotency_key TEXT,
                args_json TEXT,
                draft_json TEXT,
                created_at TEXT,
                updated_at TEXT,
                installation_scope_id TEXT,
                workspace_id TEXT,
                profile_key TEXT,
                agent_instance_id TEXT,
                workspace_version INTEGER,
                agent_instance_version INTEGER,
                request_hash_version TEXT,
                idempotency_key_version TEXT,
                idempotency_scope_hash TEXT,
                dispatch_state TEXT
            );
            """
        )


def _backup_manifest(path: Path) -> Path:
    backup = path.with_name("backup.json")
    backup.write_text(json.dumps({"digest": "sha256:backup"}), encoding="utf-8")
    return backup


def _insert_single_tenant_rows(path: Path) -> None:
    with _connect(path) as con:
        con.execute(
            "INSERT INTO conversations(id,tenant_id,user_id,project) VALUES (?,?,?,?)",
            ("conv-crm", "tenant-a", "user-a", "crm"),
        )
        con.execute(
            "INSERT INTO messages(tenant_id,conversation_id,role,content) VALUES (?,?,?,?)",
            ("tenant-a", "conv-crm", "user", "secret prompt must not be in manifest"),
        )
        con.execute(
            "INSERT INTO conversations(id,tenant_id,user_id,project) VALUES (?,?,?,?)",
            ("conv-biao", "tenant-a", "user-a", "biao"),
        )
        con.execute(
            "INSERT INTO memory(tenant_id,user_id,project,type,name,content) VALUES (?,?,?,?,?,?)",
            ("tenant-a", "user-a", "crm", "note", "legacy", "memory body"),
        )
        con.execute(
            """
            INSERT INTO run_events(
                event_id,tenant_id,run_id,seq,project,agent_profile,event_type,
                payload_json,created_at,hash
            ) VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                "evt-1",
                "tenant-a",
                "run-1",
                1,
                "crm",
                "crm",
                "started",
                '{"secret":"redacted"}',
                "2026-07-28T00:00:00Z",
                "old-hash",
            ),
        )
        con.execute(
            """
            INSERT INTO approval_requests(
                approval_id,tenant_id,run_id,user_id,project,tool_name,status,
                idempotency_key,args_json,draft_json,created_at,updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                "approval-1",
                "tenant-a",
                "run-1",
                "user-a",
                "crm",
                "tool.write",
                "pending",
                "idem-1",
                "{}",
                "{}",
                "2026-07-28T00:00:00Z",
                "2026-07-28T00:00:00Z",
            ),
        )


def test_workspace_state_migration_check_is_read_only_and_redacts_payloads(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    _create_state_schema(db)
    _insert_single_tenant_rows(db)

    manifest = build_sqlite_check_manifest(state_db=db, binding=_binding())

    assert manifest["content_policy"] == {
        "payload_included": False,
        "secrets_included": False,
    }
    manifest_text = json.dumps(manifest, ensure_ascii=False)
    assert "secret prompt" not in manifest_text
    assert "memory body" not in manifest_text
    assert "redacted" not in manifest_text
    with _connect(db) as con:
        tables = {
            row["name"]
            for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert OPERATION_TABLE not in tables
    assert CHECKPOINT_TABLE not in tables
    assert QUARANTINE_TABLE not in tables


def test_workspace_state_migration_check_reports_stable_quarantine_reasons(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    _create_state_schema(db)
    _insert_single_tenant_rows(db)
    with _connect(db) as con:
        con.execute(
            "INSERT INTO conversations(id,tenant_id,user_id,project) VALUES (?,?,?,?)",
            ("conv-unknown", "tenant-a", "user-a", "custom"),
        )
        con.execute(
            "INSERT INTO conversations(id,tenant_id,user_id,project) VALUES (?,?,?,?)",
            ("conv-null", None, "user-a", "crm"),
        )
        con.execute(
            "INSERT INTO messages(tenant_id,conversation_id,role,content) VALUES (?,?,?,?)",
            ("tenant-a", "missing-parent", "user", "orphan"),
        )
        con.execute(
            """
            INSERT INTO conversations(
                id,tenant_id,user_id,project,installation_scope_id,workspace_id
            ) VALUES (?,?,?,?,?,?)
            """,
            ("conv-mixed", "tenant-a", "user-a", "crm", "inst-community", None),
        )

    manifest = build_sqlite_check_manifest(state_db=db, binding=_binding())
    reasons = {item["reason"] for item in manifest["quarantine"]}

    assert {
        "project_removed_biao",
        "project_unknown",
        "tenant_null",
        "orphan_child",
        "mixed_scope",
        "identity_locked",
        "historical_hash_preserved",
        "approval_metadata_required",
    } <= reasons


def test_workspace_state_migration_multi_tenant_blocks_automatic_mapping(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    _create_state_schema(db)
    with _connect(db) as con:
        con.execute(
            "INSERT INTO conversations(id,tenant_id,user_id,project) VALUES (?,?,?,?)",
            ("conv-a", "tenant-a", "user-a", "crm"),
        )
        con.execute(
            "INSERT INTO conversations(id,tenant_id,user_id,project) VALUES (?,?,?,?)",
            ("conv-b", "tenant-b", "user-b", "crm"),
        )

    manifest = build_sqlite_check_manifest(state_db=db, binding=_binding())

    assert not manifest["candidate_mappings"]
    assert {item["reason"] for item in manifest["quarantine"]} == {"tenant_ambiguous"}


def test_workspace_state_migration_apply_backfills_only_candidates_and_is_idempotent(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    _create_state_schema(db)
    _insert_single_tenant_rows(db)
    manifest = build_sqlite_check_manifest(state_db=db, binding=_binding())
    backup = _backup_manifest(tmp_path / "state.db")

    result = apply_sqlite_manifest(
        state_db=db,
        manifest=manifest,
        backup_manifest=backup,
        approval_id="approval-04f-1",
        binding=_binding(),
    )

    assert result["applied"] == 2
    assert result["quarantined"] >= 3
    with _connect(db) as con:
        conv = con.execute(
            "SELECT workspace_id, profile_key, agent_instance_id FROM conversations WHERE id='conv-crm'"
        ).fetchone()
        msg = con.execute(
            "SELECT workspace_id, project, profile_key, replication_id FROM messages WHERE conversation_id='conv-crm'"
        ).fetchone()
        biao = con.execute(
            "SELECT workspace_id FROM conversations WHERE id='conv-biao'"
        ).fetchone()
        quarantine_count = con.execute(
            f"SELECT COUNT(*) AS count FROM {QUARANTINE_TABLE}"
        ).fetchone()["count"]
    assert dict(conv) == {
        "workspace_id": "ws-community",
        "profile_key": "crm",
        "agent_instance_id": "agent-crm",
    }
    assert msg["workspace_id"] == "ws-community"
    assert msg["project"] == "crm"
    assert msg["profile_key"] == "crm"
    assert msg["replication_id"].startswith("wsmig-msg-")
    assert biao["workspace_id"] is None
    assert quarantine_count == result["quarantined"]

    repeated = apply_sqlite_manifest(
        state_db=db,
        manifest=manifest,
        backup_manifest=backup,
        approval_id="approval-04f-1",
        binding=_binding(),
    )
    assert repeated["applied"] == 0
    assert repeated["already_applied"] == result["applied"]


def test_workspace_state_migration_apply_requires_backup_approval_and_expected_binding(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    _create_state_schema(db)
    _insert_single_tenant_rows(db)
    manifest = build_sqlite_check_manifest(state_db=db, binding=_binding())
    missing_backup = tmp_path / "missing-backup.json"

    with pytest.raises(FileNotFoundError):
        apply_sqlite_manifest(
            state_db=db,
            manifest=manifest,
            backup_manifest=missing_backup,
            approval_id="approval-04f-1",
            binding=_binding(),
        )
    with pytest.raises(ValueError, match="approval_id"):
        apply_sqlite_manifest(
            state_db=db,
            manifest=manifest,
            backup_manifest=_backup_manifest(db),
            approval_id="!",
            binding=_binding(),
        )
    wrong_binding = MigrationBinding(
        installation_scope_id="inst-community",
        tenant_id="tenant-a",
        workspace_id="ws-other",
        agent_instance_ids=_binding().agent_instance_ids,
    )
    with pytest.raises(ValueError, match="expected binding"):
        apply_sqlite_manifest(
            state_db=db,
            manifest=manifest,
            backup_manifest=_backup_manifest(db),
            approval_id="approval-04f-1",
            binding=wrong_binding,
        )


def test_workspace_state_migration_apply_rejects_manifest_drift(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    _create_state_schema(db)
    _insert_single_tenant_rows(db)
    manifest = build_sqlite_check_manifest(state_db=db, binding=_binding())
    with _connect(db) as con:
        con.execute(
            "INSERT INTO conversations(id,tenant_id,user_id,project) VALUES (?,?,?,?)",
            ("conv-new", "tenant-a", "user-a", "crm"),
        )

    with pytest.raises(ValueError, match="manifest drift"):
        apply_sqlite_manifest(
            state_db=db,
            manifest=manifest,
            backup_manifest=_backup_manifest(db),
            approval_id="approval-04f-1",
            binding=_binding(),
        )


def test_workspace_state_migration_enforce_check_fails_closed_until_clean(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    _create_state_schema(db)
    _insert_single_tenant_rows(db)
    manifest = build_sqlite_check_manifest(state_db=db, binding=_binding())

    result = enforce_check_from_manifest(manifest)

    assert result["enforce_ready"] is False
    assert {item["reason"] for item in result["blockers"]} >= {
        "legacy_null_workspace",
        "backfillable",
        "quarantined",
    }


def test_workspace_state_migration_cli_rejects_dangerous_flags(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    _create_state_schema(db)

    with pytest.raises(SystemExit, match="dangerous"):
        migration_main(
            [
                "--check",
                "--backend",
                "sqlite",
                "--sqlite-state-db",
                str(db),
                "--manifest-out",
                str(tmp_path / "manifest.json"),
                "--expected-installation-scope-id",
                "inst-community",
                "--expected-tenant-id",
                "tenant-a",
                "--expected-workspace-id",
                "ws-community",
                "--force-map-biao-to-crm",
            ]
        )
