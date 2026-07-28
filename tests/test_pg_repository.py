import pytest

from app.persistence.factory import build_persistence, persistence_readiness
from app.persistence.pg_repo import (
    CORE_STATE_04C5_PG_MIGRATION_SQL,
    PG_SCHEMA_SQL,
    PgAuditRepository,
    PgConnectionPool,
    PgMemoryRepository,
    PgRunEventRepository,
    PgSessionRepository,
)
from app.persistence.sqlite_repo import SqliteRepository
from app.workspaces.state_scope import (
    RUN_EVENT_HASH_VERSION_V2,
    WORKSPACE_BINDING_REQUIRED,
    WORKSPACE_STATE_INTEGRITY_ERROR,
    WorkspaceStateError,
)
from vango_harness.context import Identity, RunContext
from vango_harness.messages import ToolCall


def _cfg(tmp_path, persistence: dict | None = None):
    return {
        "security": {
            "audit_db": str(tmp_path / "audit.db"),
            "audit_hmac_secret": "",
        },
        "sessions": {"db": str(tmp_path / "sessions.db")},
        "memory": {"db": str(tmp_path / "memory.db")},
        "persistence": persistence or {"backend": "sqlite"},
    }


def test_pg_schema_contains_required_tables_and_constraints():
    sql = PG_SCHEMA_SQL.lower()

    assert "create table if not exists conversations" in sql
    assert "create table if not exists memory" in sql
    assert "create table if not exists run_events" in sql
    assert "create table if not exists audit" in sql
    assert "unique(tenant_id, run_id, seq)" in sql
    assert "signature_version" in sql


def test_pg_schema_contains_04c5_workspace_expand():
    sql = (PG_SCHEMA_SQL + CORE_STATE_04C5_PG_MIGRATION_SQL).lower()

    for table in (
        "conversations",
        "messages",
        "memory",
        "run_events",
        "audit",
        "approval_requests",
        "approval_content_refs",
        "approval_operations",
    ):
        assert table in sql
    for column in (
        "installation_scope_id",
        "workspace_id",
        "profile_key",
        "agent_instance_id",
        "workspace_version",
        "agent_instance_version",
        "hash_version",
        "hash_body",
        "request_hash_version",
        "resolution_hash_version",
        "commit_fence",
        "dispatch_state",
    ):
        assert column in sql
    assert "not valid" in sql


class _RecordingCursor:
    def __init__(self, rows=None):
        self.executed: list[str] = []
        self._rows = rows or []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def execute(self, query, _parameters=None):
        self.executed.append(str(query))

    def fetchone(self):
        return None

    def fetchall(self):
        return list(self._rows)


class _RecordingConnection:
    def __init__(self, rows=None):
        self.autocommit = False
        self.cursor_instance = _RecordingCursor(rows)

    def cursor(self):
        return self.cursor_instance

    def commit(self):
        return None

    def rollback(self):
        return None


class _RecordingPgPool(PgConnectionPool):
    def __init__(self, connection):
        self.connection_instance = connection

    def connection(self):
        class _Ctx:
            def __enter__(_self):
                return self.connection_instance

            def __exit__(_self, *_args):
                return None

        return _Ctx()


class _FailOnConnectionPool:
    def connection(self):
        raise AssertionError("database must not be checked out")


def test_pg_pool_runs_04c5_migration_after_p1():
    connection = _RecordingConnection()
    pool = _RecordingPgPool(connection)

    pool.ensure_schema()

    executed = "\n".join(connection.cursor_instance.executed).lower()
    assert "create table if not exists conversations" in executed
    assert "create table if not exists versioned_configs" in executed
    assert "approval_content_refs" in executed
    assert "approval_operations" in executed
    assert executed.index("versioned_configs") < executed.index("approval_content_refs")


def test_pg_session_strict_binding_fails_before_db():
    repo = PgSessionRepository(
        _FailOnConnectionPool(),
        ensure_schema=False,
        require_workspace_binding=True,
    )

    with pytest.raises(WorkspaceStateError) as caught:
        repo.create_conversation("u1", "title", "crm", "c1", tenant_id="tenant-a")

    assert caught.value.code == WORKSPACE_BINDING_REQUIRED


def test_pg_memory_strict_binding_fails_before_db():
    repo = PgMemoryRepository(
        _FailOnConnectionPool(),
        ensure_schema=False,
        require_workspace_binding=True,
    )

    with pytest.raises(WorkspaceStateError) as caught:
        repo.add("u1", "crm", "fact", "n1", "content", [0.1], tenant_id="tenant-a")

    assert caught.value.code == WORKSPACE_BINDING_REQUIRED


def test_pg_run_event_v2_requires_materialized_hash_body_before_db():
    repo = PgRunEventRepository(_FailOnConnectionPool(), ensure_schema=False)

    with pytest.raises(WorkspaceStateError) as caught:
        repo.insert_event(
            {
                "event_id": "event-1",
                "tenant_id": "tenant-a",
                "installation_scope_id": "install-01",
                "workspace_id": "workspace-a",
                "project": "crm",
                "profile_key": "crm",
                "agent_instance_id": "agent-01",
                "workspace_version": 7,
                "agent_instance_version": 11,
                "run_id": "run-1",
                "seq": 1,
                "event_type": "started",
                "payload": {},
                "created_at": "2026-07-27T00:00:00Z",
                "hash_version": RUN_EVENT_HASH_VERSION_V2,
                "hash": "0" * 64,
            }
        )

    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR


def test_pg_approval_strict_binding_fails_before_db():
    from app.persistence.pg_repo import PgApprovalRepository

    repo = PgApprovalRepository(
        _FailOnConnectionPool(),
        ensure_schema=False,
        require_workspace_binding=True,
    )
    ctx = RunContext(
        run_id="run-approval",
        request_id="req-approval",
        trace_id="trace-approval",
        thread_id="thread-approval",
        tenant_id="tenant-a",
        identity=Identity(user_id="maker-a"),
        project="crm",
    )

    with pytest.raises(WorkspaceStateError) as caught:
        repo.create_or_get(
            ctx,
            ToolCall(id="call-1", name="write_plan", arguments={"text": "x"}),
            idempotency_key="pg-approval-strict",
            draft={"preview": "x"},
        )

    assert caught.value.code == WORKSPACE_BINDING_REQUIRED


def test_pg_audit_verify_counts_workspace_v2_and_platform_v2():
    rows = [
        {
            "id": 1,
            "tenant_id": "tenant-a",
            "chain_date": "2026-07-27",
            "body": None,
            "prev_hash": None,
            "hash": "legacy-hash",
            "signature": None,
            "signature_version": None,
            "scope_kind": None,
            "hash_version": None,
        },
        {
            "id": 2,
            "tenant_id": "tenant-a",
            "chain_date": "2026-07-27",
            "body": None,
            "prev_hash": None,
            "hash": "workspace-hash",
            "signature": None,
            "signature_version": None,
            "scope_kind": "workspace",
            "hash_version": "workspace-audit-v2",
        },
        {
            "id": 3,
            "tenant_id": "tenant-a",
            "chain_date": "2026-07-27",
            "body": None,
            "prev_hash": None,
            "hash": "platform-hash",
            "signature": None,
            "signature_version": None,
            "scope_kind": "platform",
            "hash_version": "workspace-audit-platform-v2",
        },
    ]
    repo = PgAuditRepository(_RecordingPgPool(_RecordingConnection(rows)), ensure_schema=False)

    result = repo.verify_chain()

    assert result["ok"] is False
    assert result["integrity_ok"] is True
    assert result["verification_status"] == "unverifiable"
    assert result["legacy"] == 1
    assert result["workspace_v2"] == 1
    assert result["platform_v2"] == 1


def test_factory_default_sqlite_does_not_require_pg(tmp_path):
    bundle = build_persistence(_cfg(tmp_path))

    assert bundle.backend == "sqlite"
    assert bundle.dual_write is False
    assert bundle.pg_pool is None
    assert isinstance(bundle.audit, SqliteRepository)
    assert persistence_readiness(bundle)["ok"] is True


@pytest.mark.parametrize(
    "persistence",
    [
        {"backend": "pg", "pg_dsn": ""},
        {"backend": "sqlite", "pg_dsn": "", "dual_write": {"enabled": True}},
        {"backend": "sqlite", "pg_dsn": "", "readiness": {"require_pg": True}},
    ],
)
def test_factory_requires_pg_dsn_when_pg_is_enabled(tmp_path, persistence):
    with pytest.raises(ValueError, match="pg_dsn"):
        build_persistence(_cfg(tmp_path, persistence))
