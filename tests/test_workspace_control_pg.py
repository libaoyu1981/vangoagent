from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
import os
import threading
from typing import Any
import uuid

import psycopg2
import psycopg2.extensions
import psycopg2.pool
from psycopg2 import sql
import pytest

from app.persistence.pg_repo import PgConnectionPool
from app.persistence.workspace_pg_repo import (
    PostgresWorkspaceControlRepository,
)
from app.persistence.workspace_migrations import WORKSPACE_CONTROL_MIGRATIONS
from app.workspaces.contracts import (
    ActorContext,
    AgentCatalogEntry,
    AgentCatalogPolicy,
    AgentInstanceStatus,
    CreateWorkspaceCommand,
    DisableAgentCommand,
    EditionQuotaSnapshot,
    EnableAgentCommand,
    UpdateWorkspaceCommand,
    WorkspaceBootstrapCommand,
    WorkspaceControlError,
)


COMMUNITY_QUOTA = EditionQuotaSnapshot(
    edition="community",
    max_workspaces=1,
    max_enabled_agent_instances=3,
    max_enabled_agents_per_workspace=3,
)
COMMUNITY_CATALOG = AgentCatalogPolicy(
    entries=(
        AgentCatalogEntry("crm", "project-crm"),
        AgentCatalogEntry("erp", "project-erp"),
        AgentCatalogEntry("mall", "project-mall"),
    )
)
ACTOR = ActorContext(tenant_id="tenant-community", subject_id="user-admin")


class _FakeCursor:
    def __init__(self) -> None:
        self.last_query = ""

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(
        self,
        query: str,
        _parameters: tuple[Any, ...] | None = None,
    ) -> None:
        self.last_query = query

    def fetchall(self) -> list[dict[str, Any]]:
        if "to_regclass" in self.last_query:
            return [
                {"name": name, "relation": name}
                for name in (
                    "control_schema_migrations",
                    "control_edition_quota",
                    "control_workspaces",
                    "control_agent_instances",
                    "control_workspace_operations",
                    "control_outbox",
                )
            ]
        if "control_schema_migrations" in self.last_query:
            return [
                {
                    "version": migration.version,
                    "name": migration.name,
                    "checksum": migration.checksum,
                }
                for migration in WORKSPACE_CONTROL_MIGRATIONS
            ]
        return []


class _FakeConnection:
    def __init__(self) -> None:
        self.autocommit = True
        self.commits = 0
        self.rollbacks = 0
        self.cursor_instance = _FakeCursor()

    def cursor(self) -> _FakeCursor:
        return self.cursor_instance

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


class _FakePool:
    def __init__(self, connection: _FakeConnection) -> None:
        self.connection_instance = connection

    @contextmanager
    def connection(self):
        yield self.connection_instance


class _FailingPool:
    @contextmanager
    def connection(self):
        raise psycopg2.OperationalError(
            "postgresql://user:top-secret@database/production"
        )
        yield


def _repository_with_fake_pool(
    connection: _FakeConnection,
) -> PostgresWorkspaceControlRepository:
    repository = object.__new__(PostgresWorkspaceControlRepository)
    repository.pool = _FakePool(connection)
    repository._fault_injector = None
    return repository


def test_pg_transaction_forces_transaction_and_restores_autocommit() -> None:
    connection = _FakeConnection()
    repository = _repository_with_fake_pool(connection)

    with repository._transaction():
        assert connection.autocommit is False

    assert connection.commits == 1
    assert connection.rollbacks == 0
    assert connection.autocommit is True


def test_pg_transaction_rolls_back_and_restores_autocommit() -> None:
    connection = _FakeConnection()
    repository = _repository_with_fake_pool(connection)

    with pytest.raises(RuntimeError, match="injected"):
        with repository._transaction():
            assert connection.autocommit is False
            raise RuntimeError("injected")

    assert connection.commits == 0
    assert connection.rollbacks == 1
    assert connection.autocommit is True


def test_pg_schema_errors_healthy_path_reads_the_migration_ledger() -> None:
    connection = _FakeConnection()
    repository = _repository_with_fake_pool(connection)
    repository._schema_shape_valid = lambda _cursor: True

    assert repository._schema_errors() == []
    assert "control_schema_migrations" in connection.cursor_instance.last_query
    assert connection.autocommit is True


def test_pg_read_storage_failure_is_sanitized() -> None:
    repository = object.__new__(PostgresWorkspaceControlRepository)
    repository.pool = _FailingPool()
    repository._fault_injector = None

    with pytest.raises(WorkspaceControlError) as caught:
        repository.get_quota()
    assert caught.value.code == "WORKSPACE_CONTROL_STORAGE_UNAVAILABLE"
    assert caught.value.retryable is True
    assert "top-secret" not in str(caught.value)


def test_pg_pool_checkout_timeout_is_safe_and_releases_capacity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = PgConnectionPool(
        "postgresql://must-not-connect.invalid/test",
        minconn=1,
        maxconn=1,
        checkout_timeout=0.01,
    )
    assert pool._checkout_slots.acquire(blocking=False)
    initialized = False

    def fail_if_initialized():
        nonlocal initialized
        initialized = True
        raise AssertionError("the physical pool must not be initialized")

    monkeypatch.setattr(pool, "_ensure_pool", fail_if_initialized)
    with pytest.raises(psycopg2.pool.PoolError):
        with pool.connection():
            raise AssertionError("unreachable")
    assert initialized is False

    pool._checkout_slots.release()
    assert pool._checkout_slots.acquire(blocking=False)
    pool._checkout_slots.release()
    assert issubclass(psycopg2.pool.PoolError, psycopg2.Error)


def test_pg_pool_uses_threaded_connection_pool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sentinel = object()
    received: dict[str, Any] = {}

    def build_pool(*args: Any, **kwargs: Any):
        received["args"] = args
        received["kwargs"] = kwargs
        return sentinel

    monkeypatch.setattr(
        psycopg2.pool,
        "ThreadedConnectionPool",
        build_pool,
    )
    pool = PgConnectionPool(
        "postgresql://must-not-connect.invalid/test",
        minconn=1,
        maxconn=3,
    )

    assert pool._ensure_pool() is sentinel
    assert received["args"][:2] == (1, 3)


@dataclass(slots=True)
class _PgTestContext:
    admin_dsn: str
    scoped_dsn: str
    schema: str
    pool: PgConnectionPool
    repository: PostgresWorkspaceControlRepository

    def scalar(self, query: str, parameters: tuple[Any, ...] = ()) -> Any:
        with self.pool.connection() as connection:
            original_autocommit = connection.autocommit
            connection.autocommit = True
            try:
                with connection.cursor() as cursor:
                    if parameters:
                        cursor.execute(query, parameters)
                    else:
                        cursor.execute(query)
                    row = cursor.fetchone()
                    if row is None:
                        return None
                    return next(iter(dict(row).values()))
            finally:
                connection.autocommit = original_autocommit

    def execute(
        self,
        query: str,
        parameters: tuple[Any, ...] = (),
    ) -> None:
        with self.pool.connection() as connection:
            original_autocommit = connection.autocommit
            connection.autocommit = True
            try:
                with connection.cursor() as cursor:
                    if parameters:
                        cursor.execute(query, parameters)
                    else:
                        cursor.execute(query)
            finally:
                connection.autocommit = original_autocommit


def _isolated_test_dsn(dsn: str, schema: str) -> str:
    parsed = psycopg2.extensions.parse_dsn(dsn)
    database = str(parsed.get("dbname") or "")
    if not any(marker in database.lower() for marker in ("test", "pytest")):
        pytest.fail("VANGO_TEST_PG_DSN must name an isolated test/pytest database")
    return psycopg2.extensions.make_dsn(
        dsn,
        options=f"-csearch_path={schema}",
    )


@pytest.fixture
def pg_context() -> _PgTestContext:
    dsn = str(os.getenv("VANGO_TEST_PG_DSN") or "").strip()
    if not dsn:
        pytest.skip("VANGO_TEST_PG_DSN is not configured")
    schema = f"vango_workspace_{uuid.uuid4().hex}"
    scoped_dsn = _isolated_test_dsn(dsn, schema)
    with psycopg2.connect(dsn) as admin:
        admin.autocommit = True
        with admin.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    pool = PgConnectionPool(scoped_dsn, minconn=1, maxconn=25)
    repository = PostgresWorkspaceControlRepository(pool)
    context = _PgTestContext(
        admin_dsn=dsn,
        scoped_dsn=scoped_dsn,
        schema=schema,
        pool=pool,
        repository=repository,
    )
    try:
        yield context
    finally:
        pool.close()
        with psycopg2.connect(dsn) as admin:
            admin.autocommit = True
            with admin.cursor() as cursor:
                cursor.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))
                )


def _create_workspace(
    repository: PostgresWorkspaceControlRepository,
    *,
    key: str = "workspace-create",
):
    return repository.create_workspace(
        CreateWorkspaceCommand(
            actor=ACTOR,
            idempotency_key=key,
            slug=f"workspace-{key}",
            name=f"Workspace {key}",
            is_default=True,
        ),
        COMMUNITY_QUOTA,
    )


def test_pg_schema_migration_is_idempotent_and_checksum_guarded(
    pg_context: _PgTestContext,
) -> None:
    pg_context.repository.ensure_schema()
    assert pg_context.scalar("SELECT COUNT(*) FROM control_schema_migrations") == 1
    assert (
        pg_context.scalar(
            """
        SELECT COUNT(*)
        FROM information_schema.tables
        WHERE table_schema = current_schema()
          AND table_name LIKE 'control_%'
        """
        )
        == 6
    )

    pg_context.execute(
        """
        UPDATE control_schema_migrations
        SET checksum = %s
        WHERE version = 1
        """,
        ("tampered",),
    )
    with pytest.raises(WorkspaceControlError) as caught:
        pg_context.repository.ensure_schema()
    assert caught.value.code == "CONTROL_SCHEMA_CHECKSUM_MISMATCH"


def test_pg_readiness_detects_a_dropped_critical_index(
    pg_context: _PgTestContext,
) -> None:
    pg_context.execute("DROP INDEX uq_control_workspace_live_slug")

    with pytest.raises(WorkspaceControlError) as caught:
        PostgresWorkspaceControlRepository(pg_context.pool)
    assert caught.value.code == "CONTROL_SCHEMA_INTEGRITY_FAILED"

    report = pg_context.repository.integrity_report(
        COMMUNITY_QUOTA,
        COMMUNITY_CATALOG,
    )

    assert report.schema_ok is False
    assert report.increase_operations_allowed is False
    assert report.error_codes == ("CONTROL_SCHEMA_INVALID",)


def test_pg_bootstrap_persists_and_replays_without_duplicate_outbox(
    pg_context: _PgTestContext,
) -> None:
    before = pg_context.repository.integrity_report(
        COMMUNITY_QUOTA,
        COMMUNITY_CATALOG,
    )
    assert before.state == "uninitialized"
    command = WorkspaceBootstrapCommand(
        actor=ACTOR,
        idempotency_key="bootstrap-default",
    )

    first = pg_context.repository.bootstrap_default(
        command,
        COMMUNITY_QUOTA,
        COMMUNITY_CATALOG,
    )
    replay = pg_context.repository.bootstrap_default(
        command,
        COMMUNITY_QUOTA,
        COMMUNITY_CATALOG,
    )

    assert first.replayed is False
    assert replay.replayed is True
    assert replay.workspace == first.workspace
    assert replay.agent_instances == first.agent_instances
    assert {agent.profile_key for agent in first.agent_instances} == {
        "crm",
        "erp",
        "mall",
    }
    quota = pg_context.repository.get_quota()
    assert quota is not None
    assert (quota.workspace_count, quota.enabled_agent_count) == (1, 3)
    assert pg_context.scalar("SELECT COUNT(*) FROM control_outbox") == 1
    bootstrap_payload = pg_context.scalar(
        """
        SELECT payload_json
        FROM control_outbox
        WHERE event_type = 'workspace.bootstrap.completed'
        """
    )
    assert set(bootstrap_payload) == {
        "workspace_id",
        "agent_instance_ids",
        "changed",
    }
    assert pg_context.scalar("SELECT COUNT(*) FROM control_workspace_operations") == 1
    restarted = PostgresWorkspaceControlRepository(
        pg_context.pool,
        ensure_schema=False,
    )
    assert restarted.get_default_workspace(ACTOR.tenant_id) == first.workspace

    conflicting = WorkspaceBootstrapCommand(
        actor=ActorContext(
            tenant_id=ACTOR.tenant_id,
            subject_id="another-bootstrap-actor",
        ),
        idempotency_key="bootstrap-default",
    )
    with pytest.raises(WorkspaceControlError) as caught:
        restarted.bootstrap_default(
            conflicting,
            COMMUNITY_QUOTA,
            COMMUNITY_CATALOG,
        )
    assert caught.value.code == "IDEMPOTENCY_KEY_REUSED"

    second_key = WorkspaceBootstrapCommand(
        actor=ACTOR,
        idempotency_key="bootstrap-second-key",
    )
    no_change = restarted.bootstrap_default(
        second_key,
        COMMUNITY_QUOTA,
        COMMUNITY_CATALOG,
    )
    assert no_change.replayed is False
    assert no_change.workspace == first.workspace
    assert pg_context.scalar("SELECT COUNT(*) FROM control_outbox") == 2
    assert pg_context.scalar("SELECT COUNT(*) FROM control_workspace_operations") == 2


def test_pg_new_bootstrap_key_accepts_renamed_and_disabled_current_state(
    pg_context: _PgTestContext,
) -> None:
    command = WorkspaceBootstrapCommand(
        actor=ACTOR,
        idempotency_key="bootstrap-before-user-mutations",
    )
    first = pg_context.repository.bootstrap_default(
        command,
        COMMUNITY_QUOTA,
        COMMUNITY_CATALOG,
    )
    renamed = pg_context.repository.update_workspace(
        UpdateWorkspaceCommand(
            actor=ACTOR,
            idempotency_key="rename-before-restart",
            workspace_id=first.workspace.workspace_id,
            name="Renamed Community Workspace",
            expected_version=first.workspace.version,
        ),
        COMMUNITY_QUOTA,
    )
    disabled = pg_context.repository.disable_agent(
        DisableAgentCommand(
            actor=ACTOR,
            idempotency_key="disable-before-restart",
            agent_instance_id=first.agent_instances[0].agent_instance_id,
            expected_version=first.agent_instances[0].version,
        ),
        COMMUNITY_QUOTA,
    )

    current = pg_context.repository.bootstrap_default(
        WorkspaceBootstrapCommand(
            actor=ACTOR,
            idempotency_key="bootstrap-after-user-mutations",
        ),
        COMMUNITY_QUOTA,
        COMMUNITY_CATALOG,
    )

    assert current.replayed is False
    assert current.workspace == renamed
    assert (
        next(
            agent
            for agent in current.agent_instances
            if agent.agent_instance_id == disabled.agent_instance_id
        )
        == disabled
    )
    assert {agent.status for agent in current.agent_instances} == {
        AgentInstanceStatus.ENABLED,
        AgentInstanceStatus.DISABLED,
    }

    pg_context.execute(
        """
        UPDATE control_agent_instances
        SET status = 'archived', version = version + 1
        WHERE agent_instance_id = %s
        """,
        (disabled.agent_instance_id,),
    )
    with pytest.raises(WorkspaceControlError) as unsupported:
        pg_context.repository.bootstrap_default(
            WorkspaceBootstrapCommand(
                actor=ACTOR,
                idempotency_key="bootstrap-after-unsupported-agent-state",
            ),
            COMMUNITY_QUOTA,
            COMMUNITY_CATALOG,
        )
    assert unsupported.value.code == "COMMUNITY_BOOTSTRAP_INTEGRITY_ERROR"


def test_pg_update_workspace_is_idempotent_versioned_and_noop_audited(
    pg_context: _PgTestContext,
) -> None:
    original = _create_workspace(pg_context.repository)
    rename = UpdateWorkspaceCommand(
        actor=ACTOR,
        idempotency_key="rename-workspace-v1",
        workspace_id=original.workspace_id,
        name="Customer Operations",
        expected_version=original.version,
    )

    updated = pg_context.repository.update_workspace(rename, COMMUNITY_QUOTA)
    replayed = pg_context.repository.update_workspace(rename, COMMUNITY_QUOTA)
    no_change = pg_context.repository.update_workspace(
        UpdateWorkspaceCommand(
            actor=ACTOR,
            idempotency_key="rename-workspace-noop",
            workspace_id=original.workspace_id,
            name=updated.name,
            expected_version=updated.version,
        ),
        COMMUNITY_QUOTA,
    )
    later = pg_context.repository.update_workspace(
        UpdateWorkspaceCommand(
            actor=ACTOR,
            idempotency_key="rename-workspace-v2",
            workspace_id=original.workspace_id,
            name="Revenue Operations",
            expected_version=updated.version,
        ),
        COMMUNITY_QUOTA,
    )
    historical = pg_context.repository.update_workspace(rename, COMMUNITY_QUOTA)

    assert updated.name == "Customer Operations"
    assert updated.version == original.version + 1
    assert updated.updated_by == ACTOR.subject_id
    assert updated.slug == original.slug
    assert updated.tenant_id == original.tenant_id
    assert updated.installation_scope_id == original.installation_scope_id
    assert updated.owner_subject_id == original.owner_subject_id
    assert updated.is_default is True
    assert updated.status == original.status
    assert replayed == updated
    assert no_change == updated
    assert later.version == updated.version + 1
    assert historical == updated
    assert pg_context.repository.get_workspace(original.workspace_id) == later

    with pytest.raises(WorkspaceControlError) as reused:
        pg_context.repository.update_workspace(
            UpdateWorkspaceCommand(
                actor=ACTOR,
                idempotency_key=rename.idempotency_key,
                workspace_id=original.workspace_id,
                name="Different Request",
                expected_version=original.version,
            ),
            COMMUNITY_QUOTA,
        )
    assert reused.value.code == "IDEMPOTENCY_KEY_REUSED"
    assert (
        pg_context.scalar(
            """
            SELECT COUNT(*)
            FROM control_workspace_operations
            WHERE operation_kind = 'update_workspace'
            """
        )
        == 3
    )
    assert (
        pg_context.scalar(
            """
            SELECT COUNT(*)
            FROM control_outbox
            WHERE event_type = 'workspace.updated'
              AND payload_json ->> 'changed' = 'false'
            """
        )
        == 1
    )
    payload = pg_context.scalar(
        """
        SELECT payload_json
        FROM control_outbox
        WHERE event_type = 'workspace.updated'
        ORDER BY created_at, outbox_id
        LIMIT 1
        """
    )
    assert set(payload) == {"workspace_id", "changed"}


@pytest.mark.parametrize(
    ("guard", "expected_code"),
    (
        ("tenant", "WORKSPACE_TENANT_MISMATCH"),
        ("version", "WORKSPACE_VERSION_CONFLICT"),
        ("default", "COMMUNITY_DEFAULT_WORKSPACE_REQUIRED"),
        ("status", "WORKSPACE_NOT_ACTIVE"),
    ),
)
def test_pg_update_workspace_guards_are_persisted_rejections(
    pg_context: _PgTestContext,
    guard: str,
    expected_code: str,
) -> None:
    original = _create_workspace(pg_context.repository)
    actor = ACTOR
    expected_version = original.version
    if guard == "tenant":
        actor = ActorContext("tenant-other", "user-other")
    elif guard == "version":
        expected_version += 1
    elif guard == "default":
        pg_context.execute(
            """
            UPDATE control_workspaces
            SET is_default = FALSE
            WHERE workspace_id = %s
            """,
            (original.workspace_id,),
        )
    else:
        pg_context.execute(
            """
            UPDATE control_workspaces
            SET status = 'suspended'
            WHERE workspace_id = %s
            """,
            (original.workspace_id,),
        )

    command = UpdateWorkspaceCommand(
        actor=actor,
        idempotency_key=f"rename-guard-{guard}",
        workspace_id=original.workspace_id,
        name="Must Not Persist",
        expected_version=expected_version,
    )
    for _ in range(2):
        with pytest.raises(WorkspaceControlError) as caught:
            pg_context.repository.update_workspace(command, COMMUNITY_QUOTA)
        assert caught.value.code == expected_code

    persisted = pg_context.repository.get_workspace(original.workspace_id)
    assert persisted is not None
    assert persisted.name == original.name
    assert (
        pg_context.scalar(
            """
            SELECT COUNT(*)
            FROM control_workspace_operations
            WHERE operation_kind = 'update_workspace'
              AND idempotency_key = %s
              AND status = 'rejected'
            """,
            (command.idempotency_key,),
        )
        == 1
    )
    assert (
        pg_context.scalar(
            """
            SELECT COUNT(*)
            FROM control_outbox
            WHERE event_type = 'workspace.updated'
            """
        )
        == 0
    )


@pytest.mark.parametrize(
    "fault_stage",
    (
        "after_workspace_update",
        "after_operation_insert",
        "before_outbox_insert",
    ),
)
def test_pg_update_workspace_faults_roll_back_the_entire_transaction(
    pg_context: _PgTestContext,
    fault_stage: str,
) -> None:
    original = _create_workspace(pg_context.repository)

    def inject(stage: str) -> None:
        if stage == fault_stage:
            raise RuntimeError(f"fault:{stage}")

    repository = PostgresWorkspaceControlRepository(
        pg_context.pool,
        ensure_schema=False,
        fault_injector=inject,
    )
    command = UpdateWorkspaceCommand(
        actor=ACTOR,
        idempotency_key=f"rename-fault-{fault_stage}",
        workspace_id=original.workspace_id,
        name="Must Roll Back",
        expected_version=original.version,
    )
    with pytest.raises(RuntimeError, match=f"fault:{fault_stage}"):
        repository.update_workspace(command, COMMUNITY_QUOTA)

    assert pg_context.repository.get_workspace(original.workspace_id) == original
    assert (
        pg_context.scalar(
            """
            SELECT COUNT(*)
            FROM control_workspace_operations
            WHERE operation_kind = 'update_workspace'
            """
        )
        == 0
    )
    assert (
        pg_context.scalar(
            """
            SELECT COUNT(*)
            FROM control_outbox
            WHERE event_type = 'workspace.updated'
            """
        )
        == 0
    )

    recovered = pg_context.repository.update_workspace(command, COMMUNITY_QUOTA)
    assert recovered.name == "Must Roll Back"
    assert recovered.version == original.version + 1


def test_pg_new_noop_operations_emit_changed_false_outbox(
    pg_context: _PgTestContext,
) -> None:
    workspace = _create_workspace(pg_context.repository)
    enabled = pg_context.repository.enable_agent(
        EnableAgentCommand(
            actor=ACTOR,
            idempotency_key="enable-noop-first",
            workspace_id=workspace.workspace_id,
            profile_key="crm",
        ),
        COMMUNITY_QUOTA,
        COMMUNITY_CATALOG,
    )
    same_enabled = pg_context.repository.enable_agent(
        EnableAgentCommand(
            actor=ACTOR,
            idempotency_key="enable-noop-second",
            workspace_id=workspace.workspace_id,
            profile_key="crm",
            expected_version=enabled.version,
        ),
        COMMUNITY_QUOTA,
        COMMUNITY_CATALOG,
    )
    assert same_enabled == enabled
    disabled = pg_context.repository.disable_agent(
        DisableAgentCommand(
            actor=ACTOR,
            idempotency_key="disable-noop-first",
            agent_instance_id=enabled.agent_instance_id,
            expected_version=enabled.version,
        ),
        COMMUNITY_QUOTA,
    )
    same_disabled = pg_context.repository.disable_agent(
        DisableAgentCommand(
            actor=ACTOR,
            idempotency_key="disable-noop-second",
            agent_instance_id=enabled.agent_instance_id,
            expected_version=disabled.version,
        ),
        COMMUNITY_QUOTA,
    )
    assert same_disabled == disabled
    assert pg_context.scalar("SELECT COUNT(*) FROM control_outbox") == 5
    assert (
        pg_context.scalar(
            """
            SELECT COUNT(*)
            FROM control_outbox
            WHERE payload_json ->> 'changed' = 'false'
            """
        )
        == 2
    )

    pg_context.execute(
        """
        UPDATE control_agent_instances
        SET status = 'archived', version = version + 1
        WHERE agent_instance_id = %s
        """,
        (enabled.agent_instance_id,),
    )
    archived = pg_context.repository.get_agent_instance(enabled.agent_instance_id)
    assert archived is not None
    with pytest.raises(WorkspaceControlError) as caught:
        pg_context.repository.disable_agent(
            DisableAgentCommand(
                actor=ACTOR,
                idempotency_key="disable-archived",
                agent_instance_id=archived.agent_instance_id,
                expected_version=archived.version,
            ),
            COMMUNITY_QUOTA,
        )
    assert caught.value.code == "AGENT_STATE_CONFLICT"


def test_pg_domain_rejection_savepoint_discards_partial_writes(
    pg_context: _PgTestContext,
) -> None:
    def inject(stage: str) -> None:
        if stage == "after_workspace_insert":
            raise WorkspaceControlError(
                "INJECTED_DOMAIN_REJECTION",
                "injected domain rejection",
            )

    repository = PostgresWorkspaceControlRepository(
        pg_context.pool,
        ensure_schema=False,
        fault_injector=inject,
    )
    with pytest.raises(WorkspaceControlError) as caught:
        _create_workspace(repository, key="domain-failure")
    assert caught.value.code == "INJECTED_DOMAIN_REJECTION"
    assert pg_context.scalar("SELECT COUNT(*) FROM control_workspaces") == 0
    quota = repository.get_quota()
    assert quota is not None
    assert quota.workspace_count == 0
    assert pg_context.scalar("SELECT COUNT(*) FROM control_outbox") == 0
    assert (
        pg_context.scalar(
            """
            SELECT COUNT(*)
            FROM control_workspace_operations
            WHERE status = 'rejected'
              AND error_code = 'INJECTED_DOMAIN_REJECTION'
            """
        )
        == 1
    )


def test_pg_system_failure_rolls_back_the_entire_transaction(
    pg_context: _PgTestContext,
) -> None:
    def inject(stage: str) -> None:
        if stage == "after_workspace_insert":
            raise RuntimeError("injected database failure")

    repository = PostgresWorkspaceControlRepository(
        pg_context.pool,
        ensure_schema=False,
        fault_injector=inject,
    )
    with pytest.raises(RuntimeError, match="injected database failure"):
        _create_workspace(repository, key="system-failure")
    assert repository.get_quota() is None
    assert pg_context.scalar("SELECT COUNT(*) FROM control_workspaces") == 0
    assert pg_context.scalar("SELECT COUNT(*) FROM control_workspace_operations") == 0
    assert pg_context.scalar("SELECT COUNT(*) FROM control_outbox") == 0


def test_pg_historical_replay_precedes_current_state_checks(
    pg_context: _PgTestContext,
) -> None:
    workspace = _create_workspace(pg_context.repository)
    enabled = pg_context.repository.enable_agent(
        EnableAgentCommand(
            actor=ACTOR,
            idempotency_key="enable-crm-v1",
            workspace_id=workspace.workspace_id,
            profile_key="crm",
        ),
        COMMUNITY_QUOTA,
        COMMUNITY_CATALOG,
    )
    disabled = pg_context.repository.disable_agent(
        DisableAgentCommand(
            actor=ACTOR,
            idempotency_key="disable-crm-v1",
            agent_instance_id=enabled.agent_instance_id,
            expected_version=enabled.version,
            disabled_reason="test",
        ),
        COMMUNITY_QUOTA,
    )
    assert disabled.status is AgentInstanceStatus.DISABLED

    replayed_enable = pg_context.repository.enable_agent(
        EnableAgentCommand(
            actor=ACTOR,
            idempotency_key="enable-crm-v1",
            workspace_id=workspace.workspace_id,
            profile_key="crm",
        ),
        COMMUNITY_QUOTA,
        COMMUNITY_CATALOG,
    )
    assert replayed_enable == enabled
    assert replayed_enable.status is AgentInstanceStatus.ENABLED

    reenabled = pg_context.repository.enable_agent(
        EnableAgentCommand(
            actor=ACTOR,
            idempotency_key="enable-crm-v2",
            workspace_id=workspace.workspace_id,
            profile_key="crm",
            expected_version=disabled.version,
        ),
        COMMUNITY_QUOTA,
        COMMUNITY_CATALOG,
    )
    assert reenabled.version == disabled.version + 1
    replayed_disable = pg_context.repository.disable_agent(
        DisableAgentCommand(
            actor=ACTOR,
            idempotency_key="disable-crm-v1",
            agent_instance_id=enabled.agent_instance_id,
            expected_version=enabled.version,
            disabled_reason="test",
        ),
        COMMUNITY_QUOTA,
    )
    assert replayed_disable == disabled


def test_pg_parent_tenant_and_version_checks_are_persisted_rejections(
    pg_context: _PgTestContext,
) -> None:
    workspace = _create_workspace(pg_context.repository)
    other_actor = ActorContext("tenant-other", "user-other")
    command = EnableAgentCommand(
        actor=other_actor,
        idempotency_key="cross-tenant-enable",
        workspace_id=workspace.workspace_id,
        profile_key="crm",
    )

    for _ in range(2):
        with pytest.raises(WorkspaceControlError) as caught:
            pg_context.repository.enable_agent(
                command,
                COMMUNITY_QUOTA,
                COMMUNITY_CATALOG,
            )
        assert caught.value.code == "WORKSPACE_TENANT_MISMATCH"
    assert (
        pg_context.scalar(
            """
            SELECT COUNT(*)
            FROM control_workspace_operations
            WHERE operation_kind = 'enable_agent'
              AND idempotency_key = 'cross-tenant-enable'
              AND status = 'rejected'
            """
        )
        == 1
    )

    enabled = pg_context.repository.enable_agent(
        EnableAgentCommand(
            actor=ACTOR,
            idempotency_key="enable-for-version-check",
            workspace_id=workspace.workspace_id,
            profile_key="crm",
        ),
        COMMUNITY_QUOTA,
        COMMUNITY_CATALOG,
    )
    with pytest.raises(WorkspaceControlError) as caught:
        pg_context.repository.disable_agent(
            DisableAgentCommand(
                actor=ACTOR,
                idempotency_key="stale-disable",
                agent_instance_id=enabled.agent_instance_id,
                expected_version=enabled.version + 1,
            ),
            COMMUNITY_QUOTA,
        )
    assert caught.value.code == "AGENT_VERSION_CONFLICT"
    assert (
        pg_context.repository.get_agent_instance(enabled.agent_instance_id) == enabled
    )


def test_pg_quota_drift_blocks_increase_but_allows_disable(
    pg_context: _PgTestContext,
) -> None:
    workspace = _create_workspace(pg_context.repository)
    enabled = pg_context.repository.enable_agent(
        EnableAgentCommand(
            actor=ACTOR,
            idempotency_key="enable-before-drift",
            workspace_id=workspace.workspace_id,
            profile_key="crm",
        ),
        COMMUNITY_QUOTA,
        COMMUNITY_CATALOG,
    )
    pg_context.execute(
        """
        UPDATE control_edition_quota
        SET enabled_agent_count = 2
        WHERE quota_key = 'installation'
        """
    )

    with pytest.raises(WorkspaceControlError) as caught:
        pg_context.repository.enable_agent(
            EnableAgentCommand(
                actor=ACTOR,
                idempotency_key="enable-during-drift",
                workspace_id=workspace.workspace_id,
                profile_key="erp",
            ),
            COMMUNITY_QUOTA,
            COMMUNITY_CATALOG,
        )
    assert caught.value.code == "COMMUNITY_QUOTA_DRIFT"

    disabled = pg_context.repository.disable_agent(
        DisableAgentCommand(
            actor=ACTOR,
            idempotency_key="disable-during-drift",
            agent_instance_id=enabled.agent_instance_id,
            expected_version=enabled.version,
        ),
        COMMUNITY_QUOTA,
    )
    assert disabled.status is AgentInstanceStatus.DISABLED
    report = pg_context.repository.integrity_report(
        COMMUNITY_QUOTA,
        COMMUNITY_CATALOG,
    )
    assert report.increase_operations_allowed is True
    assert "COMMUNITY_QUOTA_DRIFT" not in report.error_codes


def test_pg_concurrent_first_create_never_exceeds_workspace_limit(
    pg_context: _PgTestContext,
) -> None:
    def create(index: int) -> str:
        try:
            pg_context.repository.create_workspace(
                CreateWorkspaceCommand(
                    actor=ACTOR,
                    idempotency_key=f"concurrent-workspace-{index}",
                    slug=f"concurrent-{index}",
                    name=f"Concurrent {index}",
                ),
                COMMUNITY_QUOTA,
            )
            return "created"
        except WorkspaceControlError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=20) as executor:
        outcomes = list(executor.map(create, range(20)))

    assert outcomes.count("created") == 1
    assert set(outcomes) <= {
        "created",
        "COMMUNITY_WORKSPACE_LIMIT_EXCEEDED",
    }
    quota = pg_context.repository.get_quota()
    assert quota is not None
    assert quota.workspace_count == 1
    assert len(pg_context.repository.list_workspaces()) == 1


def test_pg_concurrent_enable_never_exceeds_agent_limits(
    pg_context: _PgTestContext,
) -> None:
    workspace = _create_workspace(pg_context.repository)
    entries = tuple(
        AgentCatalogEntry(f"agent{index:02d}", f"project-{index:02d}")
        for index in range(20)
    )
    catalog = AgentCatalogPolicy(entries=entries)

    def enable(entry: AgentCatalogEntry) -> str:
        try:
            pg_context.repository.enable_agent(
                EnableAgentCommand(
                    actor=ACTOR,
                    idempotency_key=f"concurrent-enable-{entry.profile_key}",
                    workspace_id=workspace.workspace_id,
                    profile_key=entry.profile_key,
                ),
                COMMUNITY_QUOTA,
                catalog,
            )
            return "enabled"
        except WorkspaceControlError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=20) as executor:
        outcomes = list(executor.map(enable, entries))

    assert outcomes.count("enabled") == 3
    assert set(outcomes) <= {
        "enabled",
        "COMMUNITY_AGENT_ENABLE_LIMIT_EXCEEDED",
    }
    quota = pg_context.repository.get_quota()
    assert quota is not None
    assert quota.enabled_agent_count == 3
    agents = pg_context.repository.list_agent_instances(workspace.workspace_id)
    assert len(agents) == 3
    assert all(agent.status is AgentInstanceStatus.ENABLED for agent in agents)


def test_pg_concurrent_schema_migration_uses_advisory_lock(
    pg_context: _PgTestContext,
) -> None:
    def migrate(_: int) -> None:
        pool = PgConnectionPool(pg_context.scoped_dsn, minconn=1, maxconn=1)
        try:
            PostgresWorkspaceControlRepository(pool)
        finally:
            pool.close()

    with ThreadPoolExecutor(max_workers=10) as executor:
        list(executor.map(migrate, range(10)))
    assert pg_context.scalar("SELECT COUNT(*) FROM control_schema_migrations") == 1


def test_pg_readiness_uses_one_snapshot_during_first_bootstrap(
    pg_context: _PgTestContext,
) -> None:
    reader = PostgresWorkspaceControlRepository(
        pg_context.pool,
        ensure_schema=False,
    )
    quota_observed_empty = threading.Event()
    bootstrap_committed = threading.Event()
    original_quota_row = reader._quota_row

    def synchronized_quota_row(
        cursor: Any,
        *,
        for_update: bool,
        for_share: bool = False,
    ):
        row = original_quota_row(
            cursor,
            for_update=for_update,
            for_share=for_share,
        )
        if row is None:
            quota_observed_empty.set()
            assert bootstrap_committed.wait(timeout=10)
        return row

    reader._quota_row = synchronized_quota_row
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(
            reader.integrity_report,
            COMMUNITY_QUOTA,
            COMMUNITY_CATALOG,
        )
        assert quota_observed_empty.wait(timeout=10)
        pg_context.repository.bootstrap_default(
            WorkspaceBootstrapCommand(
                actor=ACTOR,
                idempotency_key="bootstrap-during-readiness",
            ),
            COMMUNITY_QUOTA,
            COMMUNITY_CATALOG,
        )
        bootstrap_committed.set()
        report = future.result(timeout=10)

    assert report.state == "uninitialized"
    assert report.error_codes == ()
    after = pg_context.repository.integrity_report(
        COMMUNITY_QUOTA,
        COMMUNITY_CATALOG,
    )
    assert after.ok is True
    assert after.observed_workspace_count == 1
    assert after.observed_enabled_agent_count == 3


def test_pg_concurrent_mutations_do_not_create_readiness_false_drift(
    pg_context: _PgTestContext,
) -> None:
    workspace = _create_workspace(pg_context.repository)

    def mutate() -> None:
        for profile_key in ("crm", "erp", "mall"):
            pg_context.repository.enable_agent(
                EnableAgentCommand(
                    actor=ACTOR,
                    idempotency_key=f"readiness-enable-{profile_key}",
                    workspace_id=workspace.workspace_id,
                    profile_key=profile_key,
                ),
                COMMUNITY_QUOTA,
                COMMUNITY_CATALOG,
            )

    reports = []
    with ThreadPoolExecutor(max_workers=2) as executor:
        mutation = executor.submit(mutate)
        while not mutation.done():
            reports.append(
                pg_context.repository.integrity_report(
                    COMMUNITY_QUOTA,
                    COMMUNITY_CATALOG,
                )
            )
        mutation.result(timeout=10)
    reports.append(
        pg_context.repository.integrity_report(
            COMMUNITY_QUOTA,
            COMMUNITY_CATALOG,
        )
    )
    assert reports
    assert all(report.ok for report in reports)
    assert all("COMMUNITY_QUOTA_DRIFT" not in report.error_codes for report in reports)


def test_pg_repeatable_read_readiness_does_not_lock_quota_writer(
    pg_context: _PgTestContext,
) -> None:
    _create_workspace(pg_context.repository)
    executor = ThreadPoolExecutor(max_workers=1)
    blocked = False
    report = None
    try:
        with pg_context.pool.connection() as writer:
            writer.autocommit = False
            try:
                with writer.cursor() as cursor:
                    cursor.execute(
                        """
                        SELECT *
                        FROM control_edition_quota
                        WHERE quota_key = 'installation'
                        FOR UPDATE
                        """
                    )
                    cursor.fetchone()
                    cursor.execute(
                        """
                        UPDATE control_edition_quota
                        SET version = version + 1,
                            updated_at = NOW()
                        WHERE quota_key = 'installation'
                        """
                    )
                    future = executor.submit(
                        pg_context.repository.integrity_report,
                        COMMUNITY_QUOTA,
                        COMMUNITY_CATALOG,
                    )
                    try:
                        report = future.result(timeout=3)
                    except TimeoutError:
                        blocked = True
                writer.commit()
            except Exception:
                writer.rollback()
                raise
    finally:
        executor.shutdown(wait=True)

    assert blocked is False
    assert report is not None
    assert report.ok is True


def test_pg_reused_pool_autocommit_state_does_not_disable_row_locks(
    pg_context: _PgTestContext,
) -> None:
    pg_context.pool.ensure_schema()
    with pg_context.pool.connection() as connection:
        assert connection.autocommit is False
    repository = PostgresWorkspaceControlRepository(
        pg_context.pool,
        ensure_schema=False,
    )
    workspace = _create_workspace(repository, key="autocommit-restore")
    assert workspace.workspace_id
    with pg_context.pool.connection() as connection:
        assert connection.autocommit is False
