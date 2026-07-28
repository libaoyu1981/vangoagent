from __future__ import annotations

import importlib
import sqlite3

import pytest

import app.persistence.session_repo as session_repo_module
from app.persistence.memory_repo import MemoryRepository
from app.persistence.migrations import apply_migrations
from app.persistence.session_repo import SessionRepository
from app.workspaces.state_scope import (
    WORKSPACE_BINDING_MISMATCH,
    WORKSPACE_BINDING_REQUIRED,
    WORKSPACE_BINDING_UNTRUSTED,
    WORKSPACE_STATE_PARENT_MISMATCH,
    WORKSPACE_STATE_LEGACY_AMBIGUOUS,
    WORKSPACE_STATE_LEGACY_READ_DISABLED,
    WORKSPACE_STATE_LEGACY_UNIQUE_CONFLICT,
    WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
    LegacyStateDomain,
    WorkspaceStateAuthority,
    WorkspaceStateError,
    _trusted_legacy_workspace_read,
    _trusted_workspace_descriptor_scope,
    _trusted_workspace_state_authority,
)
from vango_harness.context import _trusted_workspace_run_binding


def _boundary():
    return importlib.import_module("app.persistence.workspace_state_sqlite")


def _authority(
    *,
    enabled: bool = True,
    tenant_id: str = "tenant-a",
    workspace_id: str = "workspace-a",
    agent_instance_id: str = "agent-crm-01",
):
    binding = _trusted_workspace_run_binding(
        installation_scope_id="install-01",
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        project_id="crm",
        profile_key="crm",
        agent_instance_id=agent_instance_id,
    )
    return _trusted_workspace_state_authority(
        binding=binding,
        workspace_version=7,
        agent_instance_version=11,
        agent_enabled=enabled,
    )


def _descriptor():
    return _trusted_workspace_descriptor_scope(
        installation_scope_id="install-01",
        tenant_id="tenant-a",
        workspace_id="workspace-a",
    )


def _legacy():
    return _trusted_legacy_workspace_read(
        domain=LegacyStateDomain.SESSION,
        installation_scope_id="install-01",
        tenant_id="tenant-a",
        workspace_id="workspace-a",
        project_id="crm",
    )


@pytest.mark.parametrize("operation", ["read", "write"])
def test_normalize_state_access_captures_one_authority_snapshot(operation: str) -> None:
    authority = _authority()
    access = _boundary().normalize_state_access(
        operation=operation,
        require_workspace_binding=True,
        build_edition="community",
        authority=authority,
        tenant_id="tenant-a",
    )

    assert access.mode == "authority"
    assert access.authority is not None
    assert access.authority.authority_proof is authority
    assert access.authority.workspace_id == "workspace-a"
    assert access.authority.workspace_version == 7
    assert access.descriptor is None
    assert access.legacy is None


def test_normalize_state_access_descriptor_is_an_exclusive_boundary() -> None:
    descriptor = _descriptor()
    access = _boundary().normalize_state_access(
        operation="descriptor",
        require_workspace_binding=True,
        build_edition="community",
        descriptor_scope=descriptor,
        tenant_id="tenant-a",
    )

    assert access.mode == "descriptor"
    assert access.descriptor is not None
    assert access.descriptor.descriptor_proof is descriptor
    assert access.authority is None
    assert access.legacy is None

    with pytest.raises(WorkspaceStateError) as caught:
        _boundary().normalize_state_access(
            operation="read",
            require_workspace_binding=True,
            build_edition="community",
            descriptor_scope=descriptor,
            tenant_id="tenant-a",
        )
    assert caught.value.code == WORKSPACE_BINDING_MISMATCH


def test_normalize_state_access_legacy_requires_exact_community_selectors() -> None:
    legacy = _legacy()
    access = _boundary().normalize_state_access(
        operation="read",
        require_workspace_binding=True,
        build_edition="community",
        legacy_read=legacy,
        legacy_domain=LegacyStateDomain.SESSION,
        tenant_id="tenant-a",
        legacy_installation_scope_id="install-01",
        legacy_workspace_id="workspace-a",
        legacy_project_id="crm",
    )

    assert access.mode == "legacy_read"
    assert access.legacy is not None
    assert access.legacy.legacy_proof is legacy
    assert access.authority is None
    assert access.descriptor is None

    for missing in (
        "legacy_installation_scope_id",
        "legacy_workspace_id",
        "legacy_project_id",
    ):
        kwargs = {
            "legacy_installation_scope_id": "install-01",
            "legacy_workspace_id": "workspace-a",
            "legacy_project_id": "crm",
        }
        kwargs[missing] = None
        with pytest.raises(WorkspaceStateError) as caught:
            _boundary().normalize_state_access(
                operation="read",
                require_workspace_binding=True,
                build_edition="community",
                legacy_read=legacy,
                legacy_domain=LegacyStateDomain.SESSION,
                tenant_id="tenant-a",
                **kwargs,
            )
        assert caught.value.code == WORKSPACE_STATE_LEGACY_AMBIGUOUS


@pytest.mark.parametrize("build_edition", ["enterprise", "unknown"])
def test_normalize_state_access_rejects_legacy_outside_exact_community(
    build_edition: str,
) -> None:
    with pytest.raises(WorkspaceStateError) as caught:
        _boundary().normalize_state_access(
            operation="read",
            require_workspace_binding=True,
            build_edition=build_edition,
            legacy_read=_legacy(),
            legacy_domain=LegacyStateDomain.SESSION,
            tenant_id="tenant-a",
            legacy_installation_scope_id="install-01",
            legacy_workspace_id="workspace-a",
            legacy_project_id="crm",
        )
    assert caught.value.code == WORKSPACE_STATE_LEGACY_READ_DISABLED


def test_normalize_state_access_enterprise_v1_is_only_empty_unbound_mode() -> None:
    for operation in ("read", "write"):
        access = _boundary().normalize_state_access(
            operation=operation,
            require_workspace_binding=False,
            build_edition="enterprise",
            tenant_id="tenant-a",
        )
        assert access.mode == "enterprise_v1"
        assert access.authority is None
        assert access.descriptor is None
        assert access.legacy is None

    with pytest.raises(WorkspaceStateError) as caught:
        _boundary().normalize_state_access(
            operation="read",
            require_workspace_binding=False,
            build_edition="enterprise",
            tenant_id="tenant-a",
            legacy_workspace_id="workspace-a",
        )
    assert caught.value.code == WORKSPACE_BINDING_MISMATCH


@pytest.mark.parametrize("build_edition", ["community", "unknown"])
def test_normalize_state_access_strict_missing_proof_fails_closed(
    build_edition: str,
) -> None:
    with pytest.raises(WorkspaceStateError) as caught:
        _boundary().normalize_state_access(
            operation="read",
            require_workspace_binding=True,
            build_edition=build_edition,
            tenant_id="tenant-a",
        )
    assert caught.value.code == WORKSPACE_BINDING_REQUIRED


def test_normalize_state_access_rejects_mixed_or_untrusted_proofs() -> None:
    with pytest.raises(WorkspaceStateError) as mixed:
        _boundary().normalize_state_access(
            operation="read",
            require_workspace_binding=True,
            build_edition="community",
            authority=_authority(),
            descriptor_scope=_descriptor(),
            tenant_id="tenant-a",
        )
    assert mixed.value.code == WORKSPACE_BINDING_MISMATCH

    trusted = _authority()
    untrusted = WorkspaceStateAuthority(
        binding=trusted.binding,
        workspace_version=trusted.workspace_version,
        agent_instance_version=trusted.agent_instance_version,
        agent_enabled=True,
    )
    with pytest.raises(WorkspaceStateError) as caught:
        _boundary().normalize_state_access(
            operation="read",
            require_workspace_binding=True,
            build_edition="community",
            authority=untrusted,
            tenant_id="tenant-a",
        )
    assert caught.value.code == WORKSPACE_BINDING_UNTRUSTED


def test_normalize_state_access_rejects_disabled_authority_and_legacy_write() -> None:
    with pytest.raises(WorkspaceStateError):
        _boundary().normalize_state_access(
            operation="read",
            require_workspace_binding=True,
            build_edition="community",
            authority=_authority(enabled=False),
            tenant_id="tenant-a",
        )

    with pytest.raises(WorkspaceStateError) as caught:
        _boundary().normalize_state_access(
            operation="write",
            require_workspace_binding=True,
            build_edition="community",
            legacy_read=_legacy(),
            legacy_domain=LegacyStateDomain.SESSION,
            tenant_id="tenant-a",
            legacy_installation_scope_id="install-01",
            legacy_workspace_id="workspace-a",
            legacy_project_id="crm",
        )
    assert caught.value.code == WORKSPACE_STATE_LEGACY_READ_DISABLED


@pytest.mark.parametrize(
    ("operation", "require_binding", "build_edition"),
    [
        ("READ", True, "community"),
        ("read", 1, "community"),
        ("read", True, "COMMUNITY"),
    ],
)
def test_normalize_state_access_rejects_non_exact_control_inputs(
    operation: object,
    require_binding: object,
    build_edition: object,
) -> None:
    with pytest.raises((TypeError, ValueError)):
        _boundary().normalize_state_access(
            operation=operation,
            require_workspace_binding=require_binding,
            build_edition=build_edition,
            authority=_authority(),
            tenant_id="tenant-a",
        )


def _catalog_names(db_path, object_type: str) -> set[str]:
    with sqlite3.connect(db_path) as connection:
        return {
            str(row[0])
            for row in connection.execute(
                "select name from sqlite_master where type=?",
                (object_type,),
            )
        }


def _table_columns(db_path, table: str) -> set[str]:
    with sqlite3.connect(db_path) as connection:
        return {str(row[1]) for row in connection.execute(f"pragma table_info({table})")}


def test_session_empty_database_expands_to_v6_with_frozen_objects(tmp_path) -> None:
    db_path = tmp_path / "session-v6.db"
    SessionRepository(str(db_path))

    with sqlite3.connect(db_path) as connection:
        versions = [
            row[0]
            for row in connection.execute(
                "select version from schema_meta order by version"
            )
        ]
        conversation_columns = {
            row[1] for row in connection.execute("pragma table_info(conversations)")
        }
        message_columns = {
            row[1] for row in connection.execute("pragma table_info(messages)")
        }
        feedback_columns = {
            row[1]
            for row in connection.execute("pragma table_info(message_feedback)")
        }
        assert connection.execute("pragma integrity_check").fetchone()[0] == "ok"

    assert versions == [1, 2, 3, 4, 5, 6]
    assert {
        "installation_scope_id",
        "workspace_id",
        "profile_key",
        "agent_instance_id",
        "workspace_version",
        "agent_instance_version",
    } <= conversation_columns
    assert {
        "installation_scope_id",
        "workspace_id",
        "project",
        "profile_key",
        "agent_instance_id",
        "workspace_version",
        "agent_instance_version",
        "replication_id",
    } <= message_columns
    assert {
        "installation_scope_id",
        "workspace_id",
        "project",
        "profile_key",
        "agent_instance_id",
        "workspace_version",
        "agent_instance_version",
    } <= feedback_columns
    assert {
        "trg_conv_ws_shape_v2_insert",
        "trg_conv_ws_shape_v2_update",
        "trg_message_ws_shape_parent_v2_insert",
        "trg_message_ws_shape_parent_v2_update",
        "trg_feedback_ws_shape_parent_v2_insert",
        "trg_feedback_ws_shape_parent_v2_update",
    } <= _catalog_names(db_path, "trigger")
    assert {
        "idx_conv_ws_user_project_updated",
        "idx_msg_ws_conversation_id",
        "idx_feedback_ws_conversation",
        "uidx_messages_replication_id_not_null",
    } <= _catalog_names(db_path, "index")
    assert "messages_fts_ws_v2" in _catalog_names(db_path, "table")


def test_session_v5_expand_preserves_rows_and_leaves_v2_columns_null(tmp_path) -> None:
    db_path = tmp_path / "session-v5.db"
    with sqlite3.connect(db_path) as connection:
        connection.row_factory = sqlite3.Row
        apply_migrations(connection, session_repo_module._MIGRATIONS[:5])
        connection.execute(
            "insert into conversations("
            "id,tenant_id,user_id,title,project,created_at,updated_at,pinned"
            ") values(?,?,?,?,?,?,?,?)",
            (
                "conversation-01",
                "tenant-a",
                "user-01",
                "legacy-title",
                "crm",
                "2026-07-27T00:00:00",
                "2026-07-27T00:00:00",
                0,
            ),
        )
        connection.execute(
            "insert into messages("
            "tenant_id,conversation_id,role,content,meta,created_at"
            ") values(?,?,?,?,?,?)",
            (
                "tenant-a",
                "conversation-01",
                "user",
                "legacy-content",
                "{}",
                "2026-07-27T00:00:00",
            ),
        )
        connection.commit()

    SessionRepository(str(db_path))

    with sqlite3.connect(db_path) as connection:
        connection.row_factory = sqlite3.Row
        version = connection.execute(
            "select max(version) from schema_meta"
        ).fetchone()[0]
        conversation = connection.execute(
            "select * from conversations where id='conversation-01'"
        ).fetchone()
        message = connection.execute(
            "select * from messages where conversation_id='conversation-01'"
        ).fetchone()

    assert version == 6
    assert conversation["title"] == "legacy-title"
    assert message["content"] == "legacy-content"
    for row, fields in (
        (
            conversation,
            (
                "installation_scope_id",
                "workspace_id",
                "profile_key",
                "agent_instance_id",
                "workspace_version",
                "agent_instance_version",
            ),
        ),
        (
            message,
            (
                "installation_scope_id",
                "workspace_id",
                "project",
                "profile_key",
                "agent_instance_id",
                "workspace_version",
                "agent_instance_version",
                "replication_id",
            ),
        ),
    ):
        assert all(row[field] is None for field in fields)


def test_session_preflight_rejects_memory_domain_without_pollution(tmp_path) -> None:
    db_path = tmp_path / "wrong-domain.db"
    MemoryRepository(str(db_path))
    before = _catalog_names(db_path, "table")

    with pytest.raises(WorkspaceStateError) as caught:
        SessionRepository(str(db_path))

    assert caught.value.code == "WORKSPACE_STATE_DATABASE_PATH_CONFLICT"
    assert _catalog_names(db_path, "table") == before
    assert "conversations" not in before
    assert "messages" not in before


def test_session_strict_constructor_is_immutable_and_requires_v2_fts(tmp_path) -> None:
    repository = SessionRepository(
        str(tmp_path / "strict-session.db"),
        require_workspace_binding=True,
    )

    assert repository.require_workspace_binding is True
    assert repository.build_edition == "enterprise"
    with pytest.raises(AttributeError):
        repository.require_workspace_binding = False
    with pytest.raises(AttributeError):
        repository.build_edition = "community"


def test_session_v6_triggers_reject_partial_shape_direct_sql(tmp_path) -> None:
    db_path = tmp_path / "session-trigger.db"
    SessionRepository(str(db_path))

    with sqlite3.connect(db_path) as connection:
        with pytest.raises(sqlite3.IntegrityError) as caught:
            connection.execute(
                "insert into conversations("
                "id,tenant_id,user_id,title,project,created_at,updated_at,"
                "installation_scope_id"
                ") values(?,?,?,?,?,?,?,?)",
                (
                    "partial-01",
                    "tenant-a",
                    "user-01",
                    "partial",
                    "crm",
                    "2026-07-27T00:00:00",
                    "2026-07-27T00:00:00",
                    "install-01",
                ),
            )
    assert str(caught.value) == "WORKSPACE_STATE_INTEGRITY_ERROR"


def test_session_reopen_fingerprint_rejects_same_name_fake_parent_trigger(
    tmp_path,
) -> None:
    db_path = tmp_path / "session-fake-trigger.db"
    SessionRepository(str(db_path))
    with sqlite3.connect(db_path) as connection:
        connection.executescript(
            """
            drop trigger trg_message_ws_shape_parent_v2_insert;
            create trigger trg_message_ws_shape_parent_v2_insert
            before insert on messages begin
              select 1;
            end;
            """
        )

    with pytest.raises(WorkspaceStateError) as caught:
        SessionRepository(str(db_path))

    assert caught.value.code == WORKSPACE_STATE_SCHEMA_NOT_EXPANDED


def test_session_parent_trigger_rejects_cross_workspace_message_child(
    tmp_path,
) -> None:
    db_path = tmp_path / "session-parent-mismatch.db"
    SessionRepository(str(db_path))

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "insert into conversations("
            "id,tenant_id,user_id,title,project,created_at,updated_at,"
            "installation_scope_id,workspace_id,profile_key,agent_instance_id,"
            "workspace_version,agent_instance_version"
            ") values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "conversation-01",
                "tenant-a",
                "user-01",
                "title",
                "crm",
                "2026-07-27T00:00:00",
                "2026-07-27T00:00:00",
                "install-01",
                "workspace-a",
                "crm",
                "agent-crm-01",
                7,
                11,
            ),
        )
        with pytest.raises(sqlite3.IntegrityError) as caught:
            connection.execute(
                "insert into messages("
                "tenant_id,conversation_id,role,content,meta,created_at,"
                "installation_scope_id,workspace_id,project,profile_key,"
                "agent_instance_id,workspace_version,agent_instance_version,"
                "replication_id"
                ") values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "tenant-a",
                    "conversation-01",
                    "user",
                    "cross workspace",
                    "{}",
                    "2026-07-27T00:00:00",
                    "install-01",
                    "workspace-b",
                    "crm",
                    "crm",
                    "agent-crm-01",
                    7,
                    11,
                    "11111111-1111-4111-8111-111111111111",
                ),
            )

    assert str(caught.value) == WORKSPACE_STATE_PARENT_MISMATCH


def test_session_reopen_rejects_v2_fts_replaced_by_plain_table(tmp_path) -> None:
    db_path = tmp_path / "session-fake-fts.db"
    SessionRepository(str(db_path))
    with sqlite3.connect(db_path) as connection:
        connection.executescript(
            """
            drop table messages_fts_ws_v2;
            create table messages_fts_ws_v2(content text);
            """
        )

    with pytest.raises(WorkspaceStateError) as caught:
        SessionRepository(str(db_path))

    assert caught.value.code == WORKSPACE_STATE_SCHEMA_NOT_EXPANDED


def test_session_migration_sqlite_failure_maps_error_and_rolls_back(
    tmp_path,
    monkeypatch,
) -> None:
    db_path = tmp_path / "session-migration-rollback.db"
    with sqlite3.connect(db_path) as connection:
        apply_migrations(connection, session_repo_module._MIGRATIONS[:5])

    original_statements = session_repo_module._session_v6_statements()
    monkeypatch.setattr(
        session_repo_module,
        "_session_v6_statements",
        lambda: [*original_statements, "create table conversations(id text)"],
    )

    with pytest.raises(WorkspaceStateError) as caught:
        SessionRepository(str(db_path))

    assert caught.value.code == WORKSPACE_STATE_SCHEMA_NOT_EXPANDED
    assert "workspace_id" not in _table_columns(db_path, "conversations")
    with sqlite3.connect(db_path) as connection:
        assert connection.execute("select max(version) from schema_meta").fetchone()[0] == 5


def test_session_strict_public_methods_require_authority_before_writes(tmp_path) -> None:
    repository = SessionRepository(
        str(tmp_path / "strict-public.db"),
        require_workspace_binding=True,
    )

    with pytest.raises(WorkspaceStateError) as caught:
        repository.create_conversation("user-01", "title", "crm", "conversation-01", tenant_id="tenant-a")

    assert caught.value.code == WORKSPACE_BINDING_REQUIRED
    with sqlite3.connect(tmp_path / "strict-public.db") as connection:
        assert connection.execute("select count(*) from conversations").fetchone()[0] == 0


def test_session_authority_v2_conversation_message_search_and_v1_invisibility(
    tmp_path,
) -> None:
    repository = SessionRepository(str(tmp_path / "session-v2-api.db"))
    authority_a = _authority(workspace_id="workspace-a", agent_instance_id="agent-a")
    authority_b = _authority(workspace_id="workspace-b", agent_instance_id="agent-b")

    repository.create_conversation(
        "user-01",
        "A",
        "crm",
        "conversation-a",
        tenant_id="tenant-a",
        authority=authority_a,
    )
    repository.create_conversation(
        "user-01",
        "B",
        "crm",
        "conversation-b",
        tenant_id="tenant-a",
        authority=authority_b,
    )
    replication_id = repository.add_message(
        "conversation-a",
        "user",
        "workspace alpha visible",
        tenant_id="tenant-a",
        authority=authority_a,
    )
    repository.add_message(
        "conversation-b",
        "user",
        "workspace alpha hidden",
        tenant_id="tenant-a",
        authority=authority_b,
    )

    assert replication_id
    assert repository.get_conversation("conversation-a", tenant_id="tenant-a") is None
    messages = repository.list_messages(
        "conversation-a",
        tenant_id="tenant-a",
        authority=authority_a,
    )
    assert messages == [
        {
            "role": "user",
            "content": "workspace alpha visible",
            "meta": {},
            "created_at": messages[0]["created_at"],
            "tenant_id": "tenant-a",
            "workspace_id": "workspace-a",
            "profile_key": "crm",
            "agent_instance_id": "agent-a",
            "replication_id": replication_id,
        }
    ]
    rows_a = repository.search_messages(
        "user-01",
        "alpha",
        tenant_id="tenant-a",
        authority=authority_a,
    )
    rows_b = repository.search_messages(
        "user-01",
        "alpha",
        tenant_id="tenant-a",
        authority=authority_b,
    )
    assert [row["conversation_id"] for row in rows_a] == ["conversation-a"]
    assert [row["conversation_id"] for row in rows_b] == ["conversation-b"]


def test_session_authority_v2_truncate_removes_v2_fts_rows(tmp_path) -> None:
    db_path = tmp_path / "session-v2-truncate.db"
    repository = SessionRepository(str(db_path))
    authority = _authority()
    repository.create_conversation(
        "user-01",
        "A",
        "crm",
        "conversation-a",
        tenant_id="tenant-a",
        authority=authority,
    )
    repository.add_message(
        "conversation-a",
        "user",
        "first alpha",
        tenant_id="tenant-a",
        authority=authority,
    )
    repository.add_message(
        "conversation-a",
        "assistant",
        "second beta",
        tenant_id="tenant-a",
        authority=authority,
    )

    repository.truncate("conversation-a", 1, tenant_id="tenant-a", authority=authority)

    assert repository.search_messages(
        "user-01",
        "beta",
        tenant_id="tenant-a",
        authority=authority,
    ) == []
    with sqlite3.connect(db_path) as connection:
        assert (
            connection.execute(
                "select count(*) from messages_fts_ws_v2 where messages_fts_ws_v2 match 'beta'"
            ).fetchone()[0]
            == 0
        )


def test_session_descriptor_scope_is_payload_free(tmp_path) -> None:
    repository = SessionRepository(str(tmp_path / "session-descriptor.db"))
    authority = _authority()
    repository.create_conversation(
        "user-01",
        "secret title",
        "crm",
        "conversation-01",
        tenant_id="tenant-a",
        authority=authority,
    )

    descriptor = repository.get_conversation_descriptor(
        "conversation-01",
        tenant_id="tenant-a",
        descriptor_scope=_descriptor(),
    )

    assert descriptor is not None
    assert descriptor["workspace_id"] == "workspace-a"
    assert descriptor["project"] == "crm"
    assert "title" not in descriptor


def test_memory_empty_database_expands_to_v5_with_v2_fts(tmp_path) -> None:
    db_path = tmp_path / "memory-v5.db"
    MemoryRepository(str(db_path))

    with sqlite3.connect(db_path) as connection:
        versions = [
            row[0]
            for row in connection.execute(
                "select version from schema_meta order by version"
            )
        ]
        columns = {row[1] for row in connection.execute("pragma table_info(memory)")}
        names = {
            row[0]
            for row in connection.execute(
                "select name from sqlite_master where type in ('table','index','trigger')"
            )
        }

    assert versions == [1, 2, 3, 4, 5]
    assert {
        "installation_scope_id",
        "workspace_id",
        "agent_instance_id",
        "workspace_version",
        "agent_instance_version",
        "record_id",
        "dedupe_scope_hash",
        "dedupe_key_version",
    } <= columns
    assert {
        "idx_memory_ws_user_project_status",
        "uidx_memory_record_id_not_null",
        "trg_memory_ws_shape_v2_insert",
        "trg_memory_ws_shape_v2_update",
        "memory_fts_ws_v2",
    } <= names


def test_memory_strict_add_requires_authority_before_write(tmp_path) -> None:
    repository = MemoryRepository(
        str(tmp_path / "memory-strict.db"),
        require_workspace_binding=True,
    )

    with pytest.raises(WorkspaceStateError) as caught:
        repository.add(
            "user-01",
            "crm",
            "fact",
            "n1",
            "content",
            [0.1, 0.2],
            tenant_id="tenant-a",
        )

    assert caught.value.code == WORKSPACE_BINDING_REQUIRED
    with sqlite3.connect(tmp_path / "memory-strict.db") as connection:
        assert connection.execute("select count(*) from memory").fetchone()[0] == 0


def test_memory_authority_v2_search_export_and_v1_invisibility(tmp_path) -> None:
    repository = MemoryRepository(str(tmp_path / "memory-v2-api.db"))
    authority_a = _authority(workspace_id="workspace-a", agent_instance_id="agent-a")
    authority_b = _authority(workspace_id="workspace-b", agent_instance_id="agent-b")

    mem_id = repository.add(
        "user-01",
        "crm",
        "fact",
        "shared-a",
        "alpha visible memory",
        [0.1, 0.2],
        tenant_id="tenant-a",
        authority=authority_a,
    )
    repository.add(
        "user-01",
        "crm",
        "fact",
        "shared-b",
        "alpha hidden memory",
        [0.1, 0.2],
        tenant_id="tenant-a",
        authority=authority_b,
    )

    assert repository.get("user-01", mem_id, tenant_id="tenant-a") is None
    rows = repository.search_text(
        "user-01",
        "crm",
        "alpha",
        tenant_id="tenant-a",
        authority=authority_a,
    )
    assert [row["name"] for row in rows] == ["shared-a"]
    assert rows[0]["workspace_id"] == "workspace-a"
    export = repository.export_user_v2(
        "user-01",
        "crm",
        tenant_id="tenant-a",
        authority=authority_a,
    )
    assert export["schema_epoch"] == "04c-expand"
    assert export["workspace_id"] == "workspace-a"
    assert [item["name"] for item in export["items"]] == ["shared-a"]


def test_memory_authority_v2_hard_delete_removes_v2_fts_rows(tmp_path) -> None:
    db_path = tmp_path / "memory-v2-delete.db"
    repository = MemoryRepository(str(db_path))
    authority = _authority()
    mem_id = repository.add(
        "user-01",
        "crm",
        "fact",
        "delete-me",
        "alpha delete memory",
        [0.1, 0.2],
        tenant_id="tenant-a",
        authority=authority,
    )

    assert repository.delete(
        "user-01",
        mem_id,
        tenant_id="tenant-a",
        hard=True,
        authority=authority,
    )

    assert repository.search_text(
        "user-01",
        "crm",
        "alpha",
        tenant_id="tenant-a",
        authority=authority,
    ) == []
    with sqlite3.connect(db_path) as connection:
        assert (
            connection.execute(
                "select count(*) from memory_fts_ws_v2 where memory_fts_ws_v2 match 'alpha'"
            ).fetchone()[0]
            == 0
        )


def test_memory_old_unique_blocks_second_workspace_overwrite(tmp_path) -> None:
    repository = MemoryRepository(str(tmp_path / "memory-unique-stop.db"))
    repository.add(
        "user-01",
        "crm",
        "fact",
        "same-name",
        "workspace a",
        [0.1, 0.2],
        tenant_id="tenant-a",
        authority=_authority(workspace_id="workspace-a", agent_instance_id="agent-a"),
    )

    with pytest.raises(WorkspaceStateError) as caught:
        repository.add(
            "user-01",
            "crm",
            "fact",
            "same-name",
            "workspace b",
            [0.1, 0.2],
            tenant_id="tenant-a",
            authority=_authority(workspace_id="workspace-b", agent_instance_id="agent-b"),
        )

    assert caught.value.code == WORKSPACE_STATE_LEGACY_UNIQUE_CONFLICT
