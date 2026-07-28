"""SQLite authority for Workspace and Agent Instance lifecycle state."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
from typing import Any, TypeVar

from app.workspaces.contracts import (
    AgentCatalogPolicy,
    AgentInstanceRecord,
    AgentInstanceStatus,
    CreateWorkspaceCommand,
    DisableAgentCommand,
    EditionQuotaRecord,
    EditionQuotaSnapshot,
    EnableAgentCommand,
    OperationStatus,
    UpdateWorkspaceCommand,
    WorkspaceBootstrapCommand,
    WorkspaceBootstrapResult,
    WorkspaceControlError,
    WorkspaceIntegrityReport,
    WorkspaceOperationKind,
    WorkspaceRecord,
    WorkspaceStatus,
    canonical_json,
    canonical_request_hash,
    new_agent_instance_id,
    new_installation_scope_id,
    new_operation_id,
    new_outbox_id,
    new_workspace_id,
    utc_now_iso,
    validate_idempotency_key,
)

from .workspace_migrations import WORKSPACE_CONTROL_MIGRATIONS


_FaultInjector = Callable[[str], None]
_T = TypeVar("_T")

_REQUIRED_TABLES = frozenset(
    {
        "control_schema_migrations",
        "control_edition_quota",
        "control_workspaces",
        "control_agent_instances",
        "control_workspace_operations",
        "control_outbox",
    }
)

_REQUIRED_COLUMNS = {
    "control_schema_migrations": {
        "version",
        "name",
        "checksum",
        "applied_at",
    },
    "control_edition_quota": {
        "quota_key",
        "installation_scope_id",
        "edition",
        "max_workspaces",
        "max_enabled_agent_instances",
        "max_enabled_agents_per_ws",
        "workspace_count",
        "enabled_agent_count",
        "version",
        "created_at",
        "updated_at",
        "reconciled_at",
    },
    "control_workspaces": {
        "workspace_id",
        "installation_scope_id",
        "tenant_id",
        "slug",
        "name",
        "status",
        "is_default",
        "quota_consuming",
        "owner_subject_id",
        "version",
        "created_by",
        "created_at",
        "updated_by",
        "updated_at",
        "archived_at",
        "purged_at",
    },
    "control_agent_instances": {
        "agent_instance_id",
        "installation_scope_id",
        "tenant_id",
        "workspace_id",
        "project_id",
        "profile_key",
        "status",
        "quota_consuming",
        "config_revision_id",
        "disabled_reason",
        "version",
        "created_by",
        "created_at",
        "updated_by",
        "updated_at",
    },
    "control_workspace_operations": {
        "operation_id",
        "installation_scope_id",
        "operation_kind",
        "idempotency_key",
        "request_hash",
        "actor_subject_id",
        "tenant_id",
        "workspace_id",
        "agent_instance_id",
        "edition",
        "edition_limits_json",
        "status",
        "result_json",
        "error_code",
        "created_at",
        "updated_at",
    },
    "control_outbox": {
        "outbox_id",
        "installation_scope_id",
        "operation_id",
        "event_type",
        "aggregate_type",
        "aggregate_id",
        "payload_json",
        "created_at",
        "published_at",
        "attempt_count",
        "last_error_code",
    },
}

_REQUIRED_NAMED_INDEXES = {
    "uq_control_workspace_live_slug": (
        "control_workspaces",
        ("tenant_id", "slug"),
        True,
        True,
    ),
    "uq_control_workspace_live_default": (
        "control_workspaces",
        ("tenant_id",),
        True,
        True,
    ),
    "ix_control_workspace_installation": (
        "control_workspaces",
        ("installation_scope_id", "status"),
        False,
        False,
    ),
    "ix_control_agent_workspace_status": (
        "control_agent_instances",
        ("workspace_id", "status"),
        False,
        False,
    ),
    "ix_control_agent_installation_status": (
        "control_agent_instances",
        ("installation_scope_id", "status"),
        False,
        False,
    ),
    "ix_control_operation_created": (
        "control_workspace_operations",
        ("created_at", "operation_id"),
        False,
        False,
    ),
    "ix_control_outbox_unpublished": (
        "control_outbox",
        ("published_at", "created_at", "outbox_id"),
        False,
        False,
    ),
}


@dataclass(frozen=True, slots=True)
class _MutationOutcome:
    result: Any
    result_payload: dict[str, Any]
    workspace_id: str | None
    agent_instance_id: str | None
    event_type: str
    aggregate_type: str
    aggregate_id: str
    event_payload: dict[str, Any]


class SQLiteWorkspaceControlRepository:
    """Single-writer SQLite implementation.

    The repository keeps no shared connection.  Every call opens an isolated
    connection, and every mutation takes SQLite's write lock with
    ``BEGIN IMMEDIATE`` before it arbitrates idempotency or reads mutable state.
    """

    def __init__(
        self,
        db_path: str | Path,
        *,
        fault_injector: _FaultInjector | None = None,
    ) -> None:
        self.db_path = str(db_path)
        self._fault_injector = fault_injector
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.db_path,
            timeout=30,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        try:
            connection.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError as error:
            # A simultaneous first opener may already be switching the
            # database into persistent WAL mode.  BEGIN IMMEDIATE below still
            # waits on busy_timeout and observes the committed journal mode.
            if "locked" not in str(error).lower():
                connection.close()
                raise
        return connection

    def _fault(self, stage: str) -> None:
        if self._fault_injector is not None:
            self._fault_injector(stage)

    def ensure_schema(self) -> None:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS control_schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    checksum TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                )
                """
            )
            known_versions = {
                migration.version for migration in WORKSPACE_CONTROL_MIGRATIONS
            }
            unknown = connection.execute(
                "SELECT version FROM control_schema_migrations"
            ).fetchall()
            if any(int(row["version"]) not in known_versions for row in unknown):
                raise WorkspaceControlError(
                    "CONTROL_SCHEMA_VERSION_UNSUPPORTED",
                    "workspace control schema is newer than this application",
                )

            for migration in WORKSPACE_CONTROL_MIGRATIONS:
                row = connection.execute(
                    """
                    SELECT name, checksum
                    FROM control_schema_migrations
                    WHERE version = ?
                    """,
                    (migration.version,),
                ).fetchone()
                if row is not None:
                    if (
                        row["name"] != migration.name
                        or row["checksum"] != migration.checksum
                    ):
                        raise WorkspaceControlError(
                            "CONTROL_SCHEMA_CHECKSUM_MISMATCH",
                            "workspace control migration checksum does not match",
                        )
                    continue

                for statement in _iter_sql_statements(migration.sqlite_sql):
                    connection.execute(statement)
                connection.execute(
                    """
                    INSERT INTO control_schema_migrations(
                        version, name, checksum, applied_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        migration.version,
                        migration.name,
                        migration.checksum,
                        utc_now_iso(),
                    ),
                )
            schema_errors = _sqlite_schema_invariant_errors(connection)
            if schema_errors:
                raise WorkspaceControlError(
                    "CONTROL_SCHEMA_INTEGRITY_FAILED",
                    "workspace control schema constraints are incomplete",
                )
            connection.execute("COMMIT")
        except Exception:
            _rollback_quietly(connection)
            raise
        finally:
            connection.close()

    def bootstrap_default(
        self,
        command: WorkspaceBootstrapCommand,
        quota_snapshot: EditionQuotaSnapshot,
        catalog: AgentCatalogPolicy,
    ) -> WorkspaceBootstrapResult:
        def apply(
            connection: sqlite3.Connection,
            quota: EditionQuotaRecord,
        ) -> _MutationOutcome:
            self._assert_increase_allowed(
                connection,
                quota,
                quota_snapshot,
                catalog,
            )
            existing_workspaces = connection.execute(
                """
                SELECT *
                FROM control_workspaces
                WHERE installation_scope_id = ?
                ORDER BY created_at, workspace_id
                """,
                (quota.installation_scope_id,),
            ).fetchall()
            if existing_workspaces:
                result = self._require_complete_bootstrap(
                    connection,
                    command,
                    quota,
                    catalog,
                    existing_workspaces,
                )
                return _MutationOutcome(
                    result=result,
                    result_payload=_bootstrap_payload(result),
                    workspace_id=result.workspace.workspace_id,
                    agent_instance_id=None,
                    event_type="workspace.bootstrap.completed",
                    aggregate_type="workspace",
                    aggregate_id=result.workspace.workspace_id,
                    event_payload={
                        "workspace_id": result.workspace.workspace_id,
                        "agent_instance_ids": [
                            item.agent_instance_id for item in result.agent_instances
                        ],
                        "changed": False,
                    },
                )

            requested_agents = len(catalog.entries)
            if quota.workspace_count + 1 > quota.max_workspaces:
                raise WorkspaceControlError(
                    "COMMUNITY_WORKSPACE_LIMIT_EXCEEDED",
                    "community edition supports only one Workspace",
                )
            if (
                quota.enabled_agent_count + requested_agents
                > quota.max_enabled_agent_instances
            ):
                raise WorkspaceControlError(
                    "COMMUNITY_AGENT_ENABLE_LIMIT_EXCEEDED",
                    "community edition enabled Agent limit would be exceeded",
                )
            if requested_agents > quota.max_enabled_agents_per_workspace:
                raise WorkspaceControlError(
                    "COMMUNITY_WORKSPACE_AGENT_LIMIT_EXCEEDED",
                    "Workspace enabled Agent limit would be exceeded",
                )

            now = utc_now_iso()
            workspace = WorkspaceRecord(
                workspace_id=new_workspace_id(),
                installation_scope_id=quota.installation_scope_id,
                tenant_id=command.actor.tenant_id,
                slug=command.slug,
                name=command.name,
                status=WorkspaceStatus.ACTIVE,
                is_default=True,
                quota_consuming=True,
                owner_subject_id=command.actor.subject_id,
                version=1,
                created_by=command.actor.subject_id,
                created_at=now,
                updated_by=command.actor.subject_id,
                updated_at=now,
            )
            self._insert_workspace(connection, workspace)
            self._fault("after_workspace_insert")

            agents: list[AgentInstanceRecord] = []
            for entry in catalog.entries:
                agent = AgentInstanceRecord(
                    agent_instance_id=new_agent_instance_id(),
                    installation_scope_id=quota.installation_scope_id,
                    tenant_id=command.actor.tenant_id,
                    workspace_id=workspace.workspace_id,
                    project_id=entry.project_id,
                    profile_key=entry.profile_key,
                    status=AgentInstanceStatus.ENABLED,
                    quota_consuming=True,
                    config_revision_id=None,
                    disabled_reason=None,
                    version=1,
                    created_by=command.actor.subject_id,
                    created_at=now,
                    updated_by=command.actor.subject_id,
                    updated_at=now,
                )
                self._insert_agent(connection, agent)
                agents.append(agent)
                self._fault("after_agent_insert")

            self._update_quota_counts(
                connection,
                quota,
                workspace_delta=1,
                enabled_agent_delta=requested_agents,
            )
            self._fault("after_counter_update")
            result = WorkspaceBootstrapResult(
                workspace=workspace,
                agent_instances=tuple(agents),
            )
            return _MutationOutcome(
                result=result,
                result_payload=_bootstrap_payload(result),
                workspace_id=workspace.workspace_id,
                agent_instance_id=None,
                event_type="workspace.bootstrap.completed",
                aggregate_type="workspace",
                aggregate_id=workspace.workspace_id,
                event_payload={
                    "workspace_id": workspace.workspace_id,
                    "agent_instance_ids": [item.agent_instance_id for item in agents],
                    "changed": True,
                },
            )

        return self._run_mutation(
            command=command,
            quota_snapshot=quota_snapshot,
            operation_kind=WorkspaceOperationKind.BOOTSTRAP_DEFAULT,
            replay_decoder=_bootstrap_from_payload,
            apply=apply,
        )

    def create_workspace(
        self,
        command: CreateWorkspaceCommand,
        quota_snapshot: EditionQuotaSnapshot,
    ) -> WorkspaceRecord:
        def apply(
            connection: sqlite3.Connection,
            quota: EditionQuotaRecord,
        ) -> _MutationOutcome:
            self._assert_increase_allowed(
                connection,
                quota,
                quota_snapshot,
            )
            slug_conflict = connection.execute(
                """
                SELECT 1
                FROM control_workspaces
                WHERE tenant_id = ? AND slug = ? AND status <> 'purged'
                """,
                (command.actor.tenant_id, command.slug),
            ).fetchone()
            if slug_conflict is not None:
                raise WorkspaceControlError(
                    "WORKSPACE_SLUG_CONFLICT",
                    "a live Workspace already uses this slug",
                )
            if command.is_default:
                default_conflict = connection.execute(
                    """
                    SELECT 1
                    FROM control_workspaces
                    WHERE tenant_id = ?
                      AND is_default = 1
                      AND status <> 'purged'
                    """,
                    (command.actor.tenant_id,),
                ).fetchone()
                if default_conflict is not None:
                    raise WorkspaceControlError(
                        "WORKSPACE_DEFAULT_CONFLICT",
                        "the tenant already has a default Workspace",
                    )
            if quota.workspace_count + 1 > quota.max_workspaces:
                raise WorkspaceControlError(
                    "COMMUNITY_WORKSPACE_LIMIT_EXCEEDED",
                    "community edition supports only one Workspace",
                )

            now = utc_now_iso()
            workspace = WorkspaceRecord(
                workspace_id=new_workspace_id(),
                installation_scope_id=quota.installation_scope_id,
                tenant_id=command.actor.tenant_id,
                slug=command.slug,
                name=command.name,
                status=WorkspaceStatus.ACTIVE,
                is_default=command.is_default,
                quota_consuming=True,
                owner_subject_id=command.actor.subject_id,
                version=1,
                created_by=command.actor.subject_id,
                created_at=now,
                updated_by=command.actor.subject_id,
                updated_at=now,
            )
            self._insert_workspace(connection, workspace)
            self._fault("after_workspace_insert")
            self._update_quota_counts(
                connection,
                quota,
                workspace_delta=1,
                enabled_agent_delta=0,
            )
            self._fault("after_counter_update")
            return _MutationOutcome(
                result=workspace,
                result_payload={"workspace": _workspace_payload(workspace)},
                workspace_id=workspace.workspace_id,
                agent_instance_id=None,
                event_type="workspace.created",
                aggregate_type="workspace",
                aggregate_id=workspace.workspace_id,
                event_payload={
                    "workspace_id": workspace.workspace_id,
                    "changed": True,
                },
            )

        return self._run_mutation(
            command=command,
            quota_snapshot=quota_snapshot,
            operation_kind=WorkspaceOperationKind.CREATE_WORKSPACE,
            replay_decoder=lambda payload: _workspace_from_payload(
                _require_mapping(payload, "workspace")
            ),
            apply=apply,
        )

    def enable_agent(
        self,
        command: EnableAgentCommand,
        quota_snapshot: EditionQuotaSnapshot,
        catalog: AgentCatalogPolicy,
    ) -> AgentInstanceRecord:
        def apply(
            connection: sqlite3.Connection,
            quota: EditionQuotaRecord,
        ) -> _MutationOutcome:
            entry = catalog.resolve(command.profile_key)
            self._assert_increase_allowed(
                connection,
                quota,
                quota_snapshot,
                catalog,
            )
            workspace_row = connection.execute(
                "SELECT * FROM control_workspaces WHERE workspace_id = ?",
                (command.workspace_id,),
            ).fetchone()
            if workspace_row is None:
                raise WorkspaceControlError(
                    "WORKSPACE_NOT_FOUND",
                    "Workspace was not found",
                )
            workspace = _workspace_from_row(workspace_row)
            if workspace.tenant_id != command.actor.tenant_id:
                raise WorkspaceControlError(
                    "WORKSPACE_TENANT_MISMATCH",
                    "the trusted actor tenant does not own this Workspace",
                )
            if workspace.installation_scope_id != quota.installation_scope_id:
                raise WorkspaceControlError(
                    "WORKSPACE_INSTALLATION_SCOPE_MISMATCH",
                    "Workspace does not belong to this installation",
                )
            if workspace.status is not WorkspaceStatus.ACTIVE:
                raise WorkspaceControlError(
                    "WORKSPACE_NOT_ACTIVE",
                    "Agent Instances can only be enabled in an active Workspace",
                )

            existing_row = connection.execute(
                """
                SELECT *
                FROM control_agent_instances
                WHERE workspace_id = ? AND profile_key = ?
                """,
                (workspace.workspace_id, entry.profile_key),
            ).fetchone()
            changed = False
            if existing_row is None:
                if command.expected_version is not None:
                    raise WorkspaceControlError(
                        "AGENT_VERSION_CONFLICT",
                        "Agent Instance version does not match expected_version",
                    )
                self._assert_agent_capacity(connection, quota, workspace)
                now = utc_now_iso()
                agent = AgentInstanceRecord(
                    agent_instance_id=new_agent_instance_id(),
                    installation_scope_id=quota.installation_scope_id,
                    tenant_id=workspace.tenant_id,
                    workspace_id=workspace.workspace_id,
                    project_id=entry.project_id,
                    profile_key=entry.profile_key,
                    status=AgentInstanceStatus.ENABLED,
                    quota_consuming=True,
                    config_revision_id=None,
                    disabled_reason=None,
                    version=1,
                    created_by=command.actor.subject_id,
                    created_at=now,
                    updated_by=command.actor.subject_id,
                    updated_at=now,
                )
                self._insert_agent(connection, agent)
                changed = True
            else:
                agent = _agent_from_row(existing_row)
                self._assert_agent_parent_and_catalog(
                    agent, workspace, entry.project_id
                )
                if (
                    command.expected_version is not None
                    and agent.version != command.expected_version
                ):
                    raise WorkspaceControlError(
                        "AGENT_VERSION_CONFLICT",
                        "Agent Instance version does not match expected_version",
                    )
                if agent.status is AgentInstanceStatus.ENABLED:
                    changed = False
                elif agent.quota_consuming:
                    raise WorkspaceControlError(
                        "AGENT_STATE_CONFLICT",
                        "Agent Instance is already in a quota-consuming transition",
                    )
                else:
                    self._assert_agent_capacity(connection, quota, workspace)
                    now = utc_now_iso()
                    cursor = connection.execute(
                        """
                        UPDATE control_agent_instances
                        SET status = 'enabled',
                            quota_consuming = 1,
                            disabled_reason = NULL,
                            version = version + 1,
                            updated_by = ?,
                            updated_at = ?
                        WHERE agent_instance_id = ? AND version = ?
                        """,
                        (
                            command.actor.subject_id,
                            now,
                            agent.agent_instance_id,
                            agent.version,
                        ),
                    )
                    if cursor.rowcount != 1:
                        raise WorkspaceControlError(
                            "AGENT_VERSION_CONFLICT",
                            "Agent Instance changed before it could be enabled",
                        )
                    agent = _agent_from_row(
                        connection.execute(
                            """
                            SELECT *
                            FROM control_agent_instances
                            WHERE agent_instance_id = ?
                            """,
                            (agent.agent_instance_id,),
                        ).fetchone()
                    )
                    changed = True

            if changed:
                self._fault("after_agent_insert")
                self._update_quota_counts(
                    connection,
                    quota,
                    workspace_delta=0,
                    enabled_agent_delta=1,
                )
                self._fault("after_counter_update")
            return _MutationOutcome(
                result=agent,
                result_payload={"agent": _agent_payload(agent)},
                workspace_id=workspace.workspace_id,
                agent_instance_id=agent.agent_instance_id,
                event_type="agent.enabled",
                aggregate_type="agent_instance",
                aggregate_id=agent.agent_instance_id,
                event_payload={
                    "workspace_id": workspace.workspace_id,
                    "agent_instance_id": agent.agent_instance_id,
                    "profile_key": agent.profile_key,
                    "changed": changed,
                },
            )

        return self._run_mutation(
            command=command,
            quota_snapshot=quota_snapshot,
            operation_kind=WorkspaceOperationKind.ENABLE_AGENT,
            replay_decoder=lambda payload: _agent_from_payload(
                _require_mapping(payload, "agent")
            ),
            apply=apply,
        )

    def update_workspace(
        self,
        command: UpdateWorkspaceCommand,
        quota_snapshot: EditionQuotaSnapshot,
    ) -> WorkspaceRecord:
        def apply(
            connection: sqlite3.Connection,
            quota: EditionQuotaRecord,
        ) -> _MutationOutcome:
            if not quota.limits_match(quota_snapshot):
                raise WorkspaceControlError(
                    "COMMUNITY_EDITION_QUOTA_MISMATCH",
                    "database quota limits do not match the immutable edition snapshot",
                )
            workspace_row = connection.execute(
                """
                SELECT *
                FROM control_workspaces
                WHERE workspace_id = ?
                """,
                (command.workspace_id,),
            ).fetchone()
            if workspace_row is None:
                raise WorkspaceControlError(
                    "WORKSPACE_NOT_FOUND",
                    "Workspace was not found",
                )
            workspace = _workspace_from_row(workspace_row)
            if workspace.tenant_id != command.actor.tenant_id:
                raise WorkspaceControlError(
                    "WORKSPACE_TENANT_MISMATCH",
                    "the trusted actor tenant does not own this Workspace",
                )
            if workspace.installation_scope_id != quota.installation_scope_id:
                raise WorkspaceControlError(
                    "WORKSPACE_INSTALLATION_SCOPE_MISMATCH",
                    "Workspace does not belong to this installation",
                )
            if not workspace.is_default:
                raise WorkspaceControlError(
                    "COMMUNITY_DEFAULT_WORKSPACE_REQUIRED",
                    "only the default community Workspace can be updated",
                )
            if workspace.status is not WorkspaceStatus.ACTIVE:
                raise WorkspaceControlError(
                    "WORKSPACE_NOT_ACTIVE",
                    "only an active Workspace can be updated",
                )
            if workspace.version != command.expected_version:
                raise WorkspaceControlError(
                    "WORKSPACE_VERSION_CONFLICT",
                    "Workspace version does not match expected_version",
                )

            changed = workspace.name != command.name
            if changed:
                now = utc_now_iso()
                cursor = connection.execute(
                    """
                    UPDATE control_workspaces
                    SET name = ?,
                        version = version + 1,
                        updated_by = ?,
                        updated_at = ?
                    WHERE workspace_id = ?
                      AND installation_scope_id = ?
                      AND tenant_id = ?
                      AND is_default = 1
                      AND status = 'active'
                      AND version = ?
                    """,
                    (
                        command.name,
                        command.actor.subject_id,
                        now,
                        workspace.workspace_id,
                        quota.installation_scope_id,
                        command.actor.tenant_id,
                        workspace.version,
                    ),
                )
                if cursor.rowcount != 1:
                    raise WorkspaceControlError(
                        "WORKSPACE_VERSION_CONFLICT",
                        "Workspace changed before it could be updated",
                    )
                self._fault("after_workspace_update")
                workspace = _workspace_from_row(
                    connection.execute(
                        """
                        SELECT *
                        FROM control_workspaces
                        WHERE workspace_id = ?
                        """,
                        (workspace.workspace_id,),
                    ).fetchone()
                )

            return _MutationOutcome(
                result=workspace,
                result_payload={"workspace": _workspace_payload(workspace)},
                workspace_id=workspace.workspace_id,
                agent_instance_id=None,
                event_type="workspace.updated",
                aggregate_type="workspace",
                aggregate_id=workspace.workspace_id,
                event_payload={
                    "workspace_id": workspace.workspace_id,
                    "changed": changed,
                },
            )

        return self._run_mutation(
            command=command,
            quota_snapshot=quota_snapshot,
            operation_kind=WorkspaceOperationKind.UPDATE_WORKSPACE,
            replay_decoder=lambda payload: _workspace_from_payload(
                _require_mapping(payload, "workspace")
            ),
            apply=apply,
            initialize_quota=False,
        )

    def disable_agent(
        self,
        command: DisableAgentCommand,
        quota_snapshot: EditionQuotaSnapshot,
    ) -> AgentInstanceRecord:
        def apply(
            connection: sqlite3.Connection,
            quota: EditionQuotaRecord,
        ) -> _MutationOutcome:
            agent_row = connection.execute(
                """
                SELECT *
                FROM control_agent_instances
                WHERE agent_instance_id = ?
                """,
                (command.agent_instance_id,),
            ).fetchone()
            if agent_row is None:
                raise WorkspaceControlError(
                    "AGENT_INSTANCE_NOT_FOUND",
                    "Agent Instance was not found",
                )
            agent = _agent_from_row(agent_row)
            workspace_row = connection.execute(
                "SELECT * FROM control_workspaces WHERE workspace_id = ?",
                (agent.workspace_id,),
            ).fetchone()
            if workspace_row is None:
                raise WorkspaceControlError(
                    "AGENT_PARENT_BINDING_MISMATCH",
                    "Agent Instance parent Workspace is missing",
                )
            workspace = _workspace_from_row(workspace_row)
            self._assert_agent_parent(agent, workspace, quota.installation_scope_id)
            if workspace.tenant_id != command.actor.tenant_id:
                raise WorkspaceControlError(
                    "WORKSPACE_TENANT_MISMATCH",
                    "the trusted actor tenant does not own this Agent Instance",
                )
            if agent.version != command.expected_version:
                raise WorkspaceControlError(
                    "AGENT_VERSION_CONFLICT",
                    "Agent Instance version does not match expected_version",
                )

            changed = False
            if agent.status is AgentInstanceStatus.DISABLED:
                changed = False
            elif not agent.quota_consuming:
                raise WorkspaceControlError(
                    "AGENT_STATE_CONFLICT",
                    "archived or quarantined Agent Instances cannot be disabled",
                )
            else:
                now = utc_now_iso()
                cursor = connection.execute(
                    """
                    UPDATE control_agent_instances
                    SET status = 'disabled',
                        quota_consuming = 0,
                        disabled_reason = ?,
                        version = version + 1,
                        updated_by = ?,
                        updated_at = ?
                    WHERE agent_instance_id = ? AND version = ?
                    """,
                    (
                        command.disabled_reason,
                        command.actor.subject_id,
                        now,
                        agent.agent_instance_id,
                        agent.version,
                    ),
                )
                if cursor.rowcount != 1:
                    raise WorkspaceControlError(
                        "AGENT_VERSION_CONFLICT",
                        "Agent Instance changed before it could be disabled",
                    )
                self._fault("after_agent_insert")
                observed_after = int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM control_agent_instances
                        WHERE quota_consuming = 1
                        """
                    ).fetchone()[0]
                )
                connection.execute(
                    """
                    UPDATE control_edition_quota
                    SET enabled_agent_count = ?,
                        version = version + 1,
                        updated_at = ?
                    WHERE quota_key = 'installation'
                    """,
                    (
                        min(
                            observed_after,
                            quota.max_enabled_agent_instances,
                        ),
                        now,
                    ),
                )
                self._fault("after_counter_update")
                agent = _agent_from_row(
                    connection.execute(
                        """
                        SELECT *
                        FROM control_agent_instances
                        WHERE agent_instance_id = ?
                        """,
                        (agent.agent_instance_id,),
                    ).fetchone()
                )
                changed = True

            return _MutationOutcome(
                result=agent,
                result_payload={"agent": _agent_payload(agent)},
                workspace_id=workspace.workspace_id,
                agent_instance_id=agent.agent_instance_id,
                event_type="agent.disabled",
                aggregate_type="agent_instance",
                aggregate_id=agent.agent_instance_id,
                event_payload={
                    "workspace_id": workspace.workspace_id,
                    "agent_instance_id": agent.agent_instance_id,
                    "profile_key": agent.profile_key,
                    "changed": changed,
                },
            )

        return self._run_mutation(
            command=command,
            quota_snapshot=quota_snapshot,
            operation_kind=WorkspaceOperationKind.DISABLE_AGENT,
            replay_decoder=lambda payload: _agent_from_payload(
                _require_mapping(payload, "agent")
            ),
            apply=apply,
            initialize_quota=False,
        )

    def _run_mutation(
        self,
        *,
        command: Any,
        quota_snapshot: EditionQuotaSnapshot,
        operation_kind: WorkspaceOperationKind,
        replay_decoder: Callable[[dict[str, Any]], _T],
        apply: Callable[[sqlite3.Connection, EditionQuotaRecord], _MutationOutcome],
        initialize_quota: bool = True,
    ) -> _T:
        idempotency_key = validate_idempotency_key(command.idempotency_key)
        request_hash = canonical_request_hash(command)
        connection = self._connect()
        rejection: WorkspaceControlError | None = None
        result: _T | None = None
        try:
            connection.execute("BEGIN IMMEDIATE")
            quota_row = connection.execute(
                """
                SELECT *
                FROM control_edition_quota
                WHERE quota_key = 'installation'
                """
            ).fetchone()
            if quota_row is None:
                if not initialize_quota:
                    raise WorkspaceControlError(
                        "WORKSPACE_CONTROL_UNINITIALIZED",
                        "workspace control has not been initialized",
                    )
                quota = self._get_or_create_quota(connection, quota_snapshot)
            else:
                quota = _quota_from_row(quota_row)
            existing = connection.execute(
                """
                SELECT *
                FROM control_workspace_operations
                WHERE installation_scope_id = ?
                  AND operation_kind = ?
                  AND idempotency_key = ?
                """,
                (
                    quota.installation_scope_id,
                    operation_kind.value,
                    idempotency_key,
                ),
            ).fetchone()
            if existing is not None:
                if existing["request_hash"] != request_hash:
                    raise WorkspaceControlError(
                        "IDEMPOTENCY_KEY_REUSED",
                        "idempotency_key was reused for a different request",
                    )
                payload = _json_object(existing["result_json"])
                if existing["status"] == OperationStatus.REJECTED.value:
                    raise WorkspaceControlError(
                        str(existing["error_code"] or "WORKSPACE_OPERATION_REJECTED"),
                        str(
                            payload.get("message")
                            or "the previous Workspace operation was rejected"
                        ),
                        retryable=bool(payload.get("retryable", False)),
                    )
                result = replay_decoder(payload)
                if isinstance(result, WorkspaceBootstrapResult):
                    result = WorkspaceBootstrapResult(
                        workspace=result.workspace,
                        agent_instances=result.agent_instances,
                        replayed=True,
                    )
                connection.execute("COMMIT")
                return result

            connection.execute("SAVEPOINT workspace_apply")
            try:
                outcome = apply(connection, quota)
            except WorkspaceControlError as error:
                connection.execute("ROLLBACK TO SAVEPOINT workspace_apply")
                connection.execute("RELEASE SAVEPOINT workspace_apply")
                self._insert_operation(
                    connection,
                    operation_id=new_operation_id(),
                    quota=quota,
                    operation_kind=operation_kind,
                    idempotency_key=idempotency_key,
                    request_hash=request_hash,
                    command=command,
                    quota_snapshot=quota_snapshot,
                    status=OperationStatus.REJECTED,
                    result_payload={
                        "message": error.message,
                        "retryable": error.retryable,
                    },
                    error_code=error.code,
                    workspace_id=None,
                    agent_instance_id=None,
                )
                connection.execute("COMMIT")
                rejection = error
            else:
                connection.execute("RELEASE SAVEPOINT workspace_apply")
                operation_id = new_operation_id()
                self._insert_operation(
                    connection,
                    operation_id=operation_id,
                    quota=quota,
                    operation_kind=operation_kind,
                    idempotency_key=idempotency_key,
                    request_hash=request_hash,
                    command=command,
                    quota_snapshot=quota_snapshot,
                    status=OperationStatus.SUCCEEDED,
                    result_payload=outcome.result_payload,
                    error_code=None,
                    workspace_id=outcome.workspace_id,
                    agent_instance_id=outcome.agent_instance_id,
                )
                self._fault("after_operation_insert")
                self._fault("before_outbox_insert")
                connection.execute(
                    """
                    INSERT INTO control_outbox(
                        outbox_id,
                        installation_scope_id,
                        operation_id,
                        event_type,
                        aggregate_type,
                        aggregate_id,
                        payload_json,
                        created_at,
                        published_at,
                        attempt_count,
                        last_error_code
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, 0, NULL)
                    """,
                    (
                        new_outbox_id(),
                        quota.installation_scope_id,
                        operation_id,
                        outcome.event_type,
                        outcome.aggregate_type,
                        outcome.aggregate_id,
                        canonical_json(outcome.event_payload),
                        utc_now_iso(),
                    ),
                )
                connection.execute("COMMIT")
                result = outcome.result
        except WorkspaceControlError:
            _rollback_quietly(connection)
            raise
        except sqlite3.IntegrityError as error:
            _rollback_quietly(connection)
            raise WorkspaceControlError(
                "WORKSPACE_CONTROL_CONSTRAINT_VIOLATION",
                "workspace control persistence constraint rejected the operation",
            ) from error
        except sqlite3.DatabaseError as error:
            _rollback_quietly(connection)
            raise WorkspaceControlError(
                "WORKSPACE_CONTROL_STORAGE_UNAVAILABLE",
                "workspace control persistence is unavailable",
                retryable=True,
            ) from error
        except Exception:
            _rollback_quietly(connection)
            raise
        finally:
            connection.close()

        if rejection is not None:
            raise rejection
        assert result is not None
        return result

    def _get_or_create_quota(
        self,
        connection: sqlite3.Connection,
        snapshot: EditionQuotaSnapshot,
    ) -> EditionQuotaRecord:
        row = connection.execute(
            "SELECT * FROM control_edition_quota WHERE quota_key = 'installation'"
        ).fetchone()
        if row is not None:
            return _quota_from_row(row)
        now = utc_now_iso()
        connection.execute(
            """
            INSERT INTO control_edition_quota(
                quota_key,
                installation_scope_id,
                edition,
                max_workspaces,
                max_enabled_agent_instances,
                max_enabled_agents_per_ws,
                workspace_count,
                enabled_agent_count,
                version,
                created_at,
                updated_at,
                reconciled_at
            ) VALUES ('installation', ?, ?, ?, ?, ?, 0, 0, 1, ?, ?, NULL)
            """,
            (
                new_installation_scope_id(),
                snapshot.edition,
                snapshot.max_workspaces,
                snapshot.max_enabled_agent_instances,
                snapshot.max_enabled_agents_per_workspace,
                now,
                now,
            ),
        )
        return _quota_from_row(
            connection.execute(
                """
                SELECT *
                FROM control_edition_quota
                WHERE quota_key = 'installation'
                """
            ).fetchone()
        )

    def _assert_increase_allowed(
        self,
        connection: sqlite3.Connection,
        quota: EditionQuotaRecord,
        snapshot: EditionQuotaSnapshot,
        catalog: AgentCatalogPolicy | None = None,
    ) -> None:
        if not quota.limits_match(snapshot):
            raise WorkspaceControlError(
                "COMMUNITY_EDITION_QUOTA_MISMATCH",
                "database quota limits do not match the immutable edition snapshot",
            )
        report = self._integrity_report_in_connection(
            connection,
            snapshot,
            catalog,
            include_schema_checks=False,
        )
        if not report.increase_operations_allowed:
            raise WorkspaceControlError(
                "COMMUNITY_QUOTA_DRIFT",
                "workspace control integrity drift blocks quota-increasing operations",
            )

    @staticmethod
    def _assert_agent_capacity(
        connection: sqlite3.Connection,
        quota: EditionQuotaRecord,
        workspace: WorkspaceRecord,
    ) -> None:
        if quota.enabled_agent_count + 1 > quota.max_enabled_agent_instances:
            raise WorkspaceControlError(
                "COMMUNITY_AGENT_ENABLE_LIMIT_EXCEEDED",
                "community edition enabled Agent limit would be exceeded",
            )
        local_count = int(
            connection.execute(
                """
                SELECT COUNT(*)
                FROM control_agent_instances
                WHERE workspace_id = ? AND quota_consuming = 1
                """,
                (workspace.workspace_id,),
            ).fetchone()[0]
        )
        if local_count + 1 > quota.max_enabled_agents_per_workspace:
            raise WorkspaceControlError(
                "COMMUNITY_WORKSPACE_AGENT_LIMIT_EXCEEDED",
                "Workspace enabled Agent limit would be exceeded",
            )

    @staticmethod
    def _assert_agent_parent(
        agent: AgentInstanceRecord,
        workspace: WorkspaceRecord,
        installation_scope_id: str,
    ) -> None:
        if (
            agent.workspace_id != workspace.workspace_id
            or agent.tenant_id != workspace.tenant_id
            or agent.installation_scope_id != workspace.installation_scope_id
            or agent.installation_scope_id != installation_scope_id
        ):
            raise WorkspaceControlError(
                "AGENT_PARENT_BINDING_MISMATCH",
                "Agent Instance parent binding is inconsistent",
            )

    def _assert_agent_parent_and_catalog(
        self,
        agent: AgentInstanceRecord,
        workspace: WorkspaceRecord,
        project_id: str,
    ) -> None:
        self._assert_agent_parent(
            agent,
            workspace,
            workspace.installation_scope_id,
        )
        if agent.project_id != project_id:
            raise WorkspaceControlError(
                "AGENT_CATALOG_BINDING_MISMATCH",
                "Agent Instance Project binding does not match the trusted catalog",
            )

    def _require_complete_bootstrap(
        self,
        connection: sqlite3.Connection,
        command: WorkspaceBootstrapCommand,
        quota: EditionQuotaRecord,
        catalog: AgentCatalogPolicy,
        workspace_rows: list[sqlite3.Row],
    ) -> WorkspaceBootstrapResult:
        if len(workspace_rows) != 1:
            raise WorkspaceControlError(
                "COMMUNITY_BOOTSTRAP_INTEGRITY_ERROR",
                "existing Workspace state is not a complete community bootstrap",
            )
        workspace = _workspace_from_row(workspace_rows[0])
        if (
            workspace.tenant_id != command.actor.tenant_id
            or workspace.slug != command.slug
            or not workspace.is_default
            or workspace.status is not WorkspaceStatus.ACTIVE
            or workspace.installation_scope_id != quota.installation_scope_id
        ):
            raise WorkspaceControlError(
                "COMMUNITY_BOOTSTRAP_INTEGRITY_ERROR",
                "existing default Workspace does not match bootstrap identity",
            )
        rows = connection.execute(
            """
            SELECT *
            FROM control_agent_instances
            WHERE workspace_id = ?
            ORDER BY profile_key
            """,
            (workspace.workspace_id,),
        ).fetchall()
        by_profile = {str(row["profile_key"]): _agent_from_row(row) for row in rows}
        if len(rows) != len(catalog.entries) or set(by_profile) != set(
            catalog.allowed_profile_keys
        ):
            raise WorkspaceControlError(
                "COMMUNITY_BOOTSTRAP_INTEGRITY_ERROR",
                "existing Agent Instances are not the complete trusted catalog",
            )
        ordered: list[AgentInstanceRecord] = []
        for entry in catalog.entries:
            agent = by_profile[entry.profile_key]
            self._assert_agent_parent_and_catalog(
                agent,
                workspace,
                entry.project_id,
            )
            if agent.status not in {
                AgentInstanceStatus.ENABLED,
                AgentInstanceStatus.DISABLED,
            }:
                raise WorkspaceControlError(
                    "COMMUNITY_BOOTSTRAP_INTEGRITY_ERROR",
                    "existing Agent Instances are not in a supported runtime state",
                )
            ordered.append(agent)
        return WorkspaceBootstrapResult(
            workspace=workspace,
            agent_instances=tuple(ordered),
        )

    @staticmethod
    def _insert_workspace(
        connection: sqlite3.Connection,
        workspace: WorkspaceRecord,
    ) -> None:
        connection.execute(
            """
            INSERT INTO control_workspaces(
                workspace_id,
                installation_scope_id,
                tenant_id,
                slug,
                name,
                status,
                is_default,
                quota_consuming,
                owner_subject_id,
                version,
                created_by,
                created_at,
                updated_by,
                updated_at,
                archived_at,
                purged_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                workspace.workspace_id,
                workspace.installation_scope_id,
                workspace.tenant_id,
                workspace.slug,
                workspace.name,
                workspace.status.value,
                int(workspace.is_default),
                int(workspace.quota_consuming),
                workspace.owner_subject_id,
                workspace.version,
                workspace.created_by,
                workspace.created_at,
                workspace.updated_by,
                workspace.updated_at,
                workspace.archived_at,
                workspace.purged_at,
            ),
        )

    @staticmethod
    def _insert_agent(
        connection: sqlite3.Connection,
        agent: AgentInstanceRecord,
    ) -> None:
        connection.execute(
            """
            INSERT INTO control_agent_instances(
                agent_instance_id,
                installation_scope_id,
                tenant_id,
                workspace_id,
                project_id,
                profile_key,
                status,
                quota_consuming,
                config_revision_id,
                disabled_reason,
                version,
                created_by,
                created_at,
                updated_by,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                agent.agent_instance_id,
                agent.installation_scope_id,
                agent.tenant_id,
                agent.workspace_id,
                agent.project_id,
                agent.profile_key,
                agent.status.value,
                int(agent.quota_consuming),
                agent.config_revision_id,
                agent.disabled_reason,
                agent.version,
                agent.created_by,
                agent.created_at,
                agent.updated_by,
                agent.updated_at,
            ),
        )

    @staticmethod
    def _update_quota_counts(
        connection: sqlite3.Connection,
        quota: EditionQuotaRecord,
        *,
        workspace_delta: int,
        enabled_agent_delta: int,
    ) -> None:
        cursor = connection.execute(
            """
            UPDATE control_edition_quota
            SET workspace_count = workspace_count + ?,
                enabled_agent_count = enabled_agent_count + ?,
                version = version + 1,
                updated_at = ?
            WHERE quota_key = 'installation' AND version = ?
            """,
            (
                workspace_delta,
                enabled_agent_delta,
                utc_now_iso(),
                quota.version,
            ),
        )
        if cursor.rowcount != 1:
            raise WorkspaceControlError(
                "QUOTA_VERSION_CONFLICT",
                "workspace quota authority changed during the operation",
                retryable=True,
            )

    @staticmethod
    def _insert_operation(
        connection: sqlite3.Connection,
        *,
        operation_id: str,
        quota: EditionQuotaRecord,
        operation_kind: WorkspaceOperationKind,
        idempotency_key: str,
        request_hash: str,
        command: Any,
        quota_snapshot: EditionQuotaSnapshot,
        status: OperationStatus,
        result_payload: dict[str, Any],
        error_code: str | None,
        workspace_id: str | None,
        agent_instance_id: str | None,
    ) -> None:
        now = utc_now_iso()
        connection.execute(
            """
            INSERT INTO control_workspace_operations(
                operation_id,
                installation_scope_id,
                operation_kind,
                idempotency_key,
                request_hash,
                actor_subject_id,
                tenant_id,
                workspace_id,
                agent_instance_id,
                edition,
                edition_limits_json,
                status,
                result_json,
                error_code,
                created_at,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                operation_id,
                quota.installation_scope_id,
                operation_kind.value,
                idempotency_key,
                request_hash,
                command.actor.subject_id,
                command.actor.tenant_id,
                workspace_id,
                agent_instance_id,
                quota_snapshot.edition,
                canonical_json(quota_snapshot.as_dict()),
                status.value,
                canonical_json(result_payload),
                error_code,
                now,
                now,
            ),
        )

    def get_quota(self) -> EditionQuotaRecord | None:
        connection = self._connect()
        try:
            row = connection.execute(
                """
                SELECT *
                FROM control_edition_quota
                WHERE quota_key = 'installation'
                """
            ).fetchone()
        finally:
            connection.close()
        return None if row is None else _quota_from_row(row)

    def get_workspace(self, workspace_id: str) -> WorkspaceRecord | None:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM control_workspaces WHERE workspace_id = ?",
                (str(workspace_id or "").strip(),),
            ).fetchone()
        finally:
            connection.close()
        return None if row is None else _workspace_from_row(row)

    def get_default_workspace(
        self,
        tenant_id: str,
    ) -> WorkspaceRecord | None:
        connection = self._connect()
        try:
            row = connection.execute(
                """
                SELECT *
                FROM control_workspaces
                WHERE tenant_id = ?
                  AND is_default = 1
                  AND status <> 'purged'
                """,
                (str(tenant_id or "").strip(),),
            ).fetchone()
        finally:
            connection.close()
        return None if row is None else _workspace_from_row(row)

    def list_workspaces(
        self,
        *,
        tenant_id: str | None = None,
    ) -> tuple[WorkspaceRecord, ...]:
        connection = self._connect()
        try:
            if tenant_id is None:
                rows = connection.execute(
                    """
                    SELECT *
                    FROM control_workspaces
                    ORDER BY created_at, workspace_id
                    """
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT *
                    FROM control_workspaces
                    WHERE tenant_id = ?
                    ORDER BY created_at, workspace_id
                    """,
                    (str(tenant_id).strip(),),
                ).fetchall()
            return tuple(_workspace_from_row(row) for row in rows)
        finally:
            connection.close()

    def get_agent_instance(
        self,
        agent_instance_id: str,
    ) -> AgentInstanceRecord | None:
        connection = self._connect()
        try:
            row = connection.execute(
                """
                SELECT *
                FROM control_agent_instances
                WHERE agent_instance_id = ?
                """,
                (str(agent_instance_id or "").strip(),),
            ).fetchone()
        finally:
            connection.close()
        return None if row is None else _agent_from_row(row)

    def list_agent_instances(
        self,
        workspace_id: str,
    ) -> tuple[AgentInstanceRecord, ...]:
        connection = self._connect()
        try:
            rows = connection.execute(
                """
                SELECT *
                FROM control_agent_instances
                WHERE workspace_id = ?
                ORDER BY profile_key, agent_instance_id
                """,
                (str(workspace_id or "").strip(),),
            ).fetchall()
        finally:
            connection.close()
        return tuple(_agent_from_row(row) for row in rows)

    def integrity_report(
        self,
        quota_snapshot: EditionQuotaSnapshot | None = None,
        catalog: AgentCatalogPolicy | None = None,
    ) -> WorkspaceIntegrityReport:
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            report = self._integrity_report_in_connection(
                connection,
                quota_snapshot,
                catalog,
            )
            connection.execute("COMMIT")
            return report
        except WorkspaceControlError as error:
            _rollback_quietly(connection)
            return WorkspaceIntegrityReport(
                initialized=True,
                schema_ok=True,
                quota_ok=False,
                relationships_ok=False,
                default_workspace_present=False,
                increase_operations_allowed=False,
                error_codes=(error.code,),
            )
        except sqlite3.DatabaseError:
            _rollback_quietly(connection)
            return WorkspaceIntegrityReport(
                initialized=False,
                schema_ok=False,
                quota_ok=False,
                relationships_ok=False,
                default_workspace_present=False,
                increase_operations_allowed=False,
                error_codes=("CONTROL_SCHEMA_INVALID",),
            )
        finally:
            connection.close()

    def _integrity_report_in_connection(
        self,
        connection: sqlite3.Connection,
        quota_snapshot: EditionQuotaSnapshot | None,
        catalog: AgentCatalogPolicy | None,
        *,
        include_schema_checks: bool = True,
    ) -> WorkspaceIntegrityReport:
        table_names = {
            str(row["name"])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        if not _REQUIRED_TABLES.issubset(table_names):
            return WorkspaceIntegrityReport(
                initialized=False,
                schema_ok=False,
                quota_ok=False,
                relationships_ok=False,
                default_workspace_present=False,
                increase_operations_allowed=False,
                error_codes=("CONTROL_SCHEMA_INVALID",),
            )
        errors: list[str] = []
        migration_rows = connection.execute(
            """
            SELECT version, name, checksum
            FROM control_schema_migrations
            ORDER BY version
            """
        ).fetchall()
        expected = {
            item.version: (item.name, item.checksum)
            for item in WORKSPACE_CONTROL_MIGRATIONS
        }
        observed_migrations = {
            int(row["version"]): (str(row["name"]), str(row["checksum"]))
            for row in migration_rows
        }
        schema_errors = _sqlite_schema_invariant_errors(
            connection,
            deep=include_schema_checks,
        )
        schema_ok = observed_migrations == expected and not schema_errors
        schema_relationships_ok = not any(
            code
            in {
                "CONTROL_FOREIGN_KEY_VIOLATION",
                "CONTROL_SCHEMA_FOREIGN_KEYS_DISABLED",
                "CONTROL_SCHEMA_FOREIGN_KEY_INVALID",
            }
            for code in schema_errors
        )
        if observed_migrations != expected:
            errors.append("CONTROL_SCHEMA_CHECKSUM_MISMATCH")
        errors.extend(schema_errors)

        quota_rows = connection.execute(
            "SELECT * FROM control_edition_quota"
        ).fetchall()
        observed_workspace_count = int(
            connection.execute(
                """
                SELECT COUNT(*)
                FROM control_workspaces
                WHERE quota_consuming = 1
                """
            ).fetchone()[0]
        )
        observed_enabled_count = int(
            connection.execute(
                """
                SELECT COUNT(*)
                FROM control_agent_instances
                WHERE quota_consuming = 1
                """
            ).fetchone()[0]
        )
        observed_agent_instance_count = int(
            connection.execute(
                "SELECT COUNT(*) FROM control_agent_instances"
            ).fetchone()[0]
        )
        if not quota_rows:
            unexpected_data = observed_workspace_count or observed_enabled_count
            if unexpected_data:
                errors.append("CONTROL_QUOTA_AUTHORITY_MISSING")
            return WorkspaceIntegrityReport(
                initialized=False,
                schema_ok=schema_ok,
                quota_ok=not bool(unexpected_data),
                relationships_ok=(
                    not bool(unexpected_data) and schema_relationships_ok
                ),
                default_workspace_present=False,
                increase_operations_allowed=schema_ok and not bool(unexpected_data),
                error_codes=tuple(errors),
                observed_workspace_count=observed_workspace_count,
                observed_enabled_agent_count=observed_enabled_count,
            )
        quota_ok = len(quota_rows) == 1
        if not quota_ok:
            errors.append("CONTROL_QUOTA_SINGLETON_INVALID")
            return WorkspaceIntegrityReport(
                initialized=True,
                schema_ok=schema_ok,
                quota_ok=False,
                relationships_ok=False,
                default_workspace_present=False,
                increase_operations_allowed=False,
                error_codes=tuple(errors),
                observed_workspace_count=observed_workspace_count,
                observed_enabled_agent_count=observed_enabled_count,
            )
        quota = _quota_from_row(quota_rows[0])
        if (
            quota.workspace_count != observed_workspace_count
            or quota.enabled_agent_count != observed_enabled_count
        ):
            quota_ok = False
            errors.append("COMMUNITY_QUOTA_DRIFT")
        if quota_snapshot is not None and not quota.limits_match(quota_snapshot):
            quota_ok = False
            errors.append("COMMUNITY_EDITION_QUOTA_MISMATCH")
        if (
            observed_workspace_count > quota.max_workspaces
            or observed_enabled_count > quota.max_enabled_agent_instances
        ):
            quota_ok = False
            errors.append("COMMUNITY_QUOTA_LIMIT_EXCEEDED")

        relationships_ok = schema_relationships_ok
        workspace_mapping_bad = int(
            connection.execute(
                """
                SELECT COUNT(*)
                FROM control_workspaces
                WHERE installation_scope_id <> ?
                   OR quota_consuming <> CASE
                        WHEN status = 'purged' THEN 0 ELSE 1
                      END
                """,
                (quota.installation_scope_id,),
            ).fetchone()[0]
        )
        agent_mapping_bad = int(
            connection.execute(
                """
                SELECT COUNT(*)
                FROM control_agent_instances a
                LEFT JOIN control_workspaces w
                  ON w.workspace_id = a.workspace_id
                WHERE w.workspace_id IS NULL
                   OR a.installation_scope_id <> ?
                   OR a.installation_scope_id <> w.installation_scope_id
                   OR a.tenant_id <> w.tenant_id
                   OR a.quota_consuming <> CASE
                        WHEN a.status IN (
                            'enabling',
                            'enabled',
                            'disabling',
                            'error_after_side_effect'
                        ) THEN 1 ELSE 0
                      END
                """,
                (quota.installation_scope_id,),
            ).fetchone()[0]
        )
        if workspace_mapping_bad:
            relationships_ok = False
            errors.append("WORKSPACE_STATUS_OR_SCOPE_DRIFT")
        if agent_mapping_bad:
            relationships_ok = False
            errors.append("AGENT_PARENT_OR_STATUS_DRIFT")
        local_over_limit = int(
            connection.execute(
                """
                SELECT COUNT(*)
                FROM (
                    SELECT workspace_id
                    FROM control_agent_instances
                    WHERE quota_consuming = 1
                    GROUP BY workspace_id
                    HAVING COUNT(*) > ?
                )
                """,
                (quota.max_enabled_agents_per_workspace,),
            ).fetchone()[0]
        )
        if local_over_limit:
            quota_ok = False
            errors.append("COMMUNITY_WORKSPACE_AGENT_LIMIT_EXCEEDED")

        catalog_complete = False
        if catalog is not None:
            trusted = catalog.as_dict()
            rows = connection.execute(
                """
                SELECT profile_key, project_id, status
                FROM control_agent_instances
                """
            ).fetchall()
            observed = {str(row["profile_key"]): str(row["project_id"]) for row in rows}
            invalid_status = any(
                str(row["status"])
                not in {
                    AgentInstanceStatus.ENABLED.value,
                    AgentInstanceStatus.DISABLED.value,
                }
                for row in rows
            )
            unexpected_binding = any(
                trusted.get(str(row["profile_key"])) != str(row["project_id"])
                for row in rows
            )
            catalog_complete = (
                len(rows) == len(trusted) and observed == trusted and not invalid_status
            )
            if unexpected_binding:
                relationships_ok = False
                errors.append("AGENT_CATALOG_BINDING_MISMATCH")

        default_present = (
            connection.execute(
                """
                SELECT 1
                FROM control_workspaces
                WHERE is_default = 1 AND status <> 'purged'
                LIMIT 1
                """
            ).fetchone()
            is not None
        )
        error_codes = tuple(dict.fromkeys(errors))
        increase_allowed = schema_ok and quota_ok and relationships_ok
        return WorkspaceIntegrityReport(
            initialized=True,
            schema_ok=schema_ok,
            quota_ok=quota_ok,
            relationships_ok=relationships_ok,
            default_workspace_present=default_present,
            increase_operations_allowed=increase_allowed,
            error_codes=error_codes,
            observed_workspace_count=observed_workspace_count,
            observed_enabled_agent_count=observed_enabled_count,
            observed_agent_instance_count=observed_agent_instance_count,
            catalog_complete=catalog_complete,
        )


def _iter_sql_statements(script: str) -> Iterator[str]:
    buffer = ""
    for line in script.splitlines():
        buffer += f"{line}\n"
        if sqlite3.complete_statement(buffer):
            statement = buffer.strip()
            buffer = ""
            if statement:
                yield statement
    if buffer.strip():
        raise WorkspaceControlError(
            "CONTROL_SCHEMA_MIGRATION_INVALID",
            "workspace control migration contains incomplete SQL",
        )


def _sqlite_schema_invariant_errors(
    connection: sqlite3.Connection,
    *,
    deep: bool = True,
) -> tuple[str, ...]:
    errors: list[str] = []
    if deep:
        integrity_rows = connection.execute("PRAGMA integrity_check").fetchall()
        if [str(row[0]).lower() for row in integrity_rows] != ["ok"]:
            errors.append("CONTROL_DATABASE_INTEGRITY_FAILED")
        if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
            errors.append("CONTROL_FOREIGN_KEY_VIOLATION")
    if int(connection.execute("PRAGMA foreign_keys").fetchone()[0]) != 1:
        errors.append("CONTROL_SCHEMA_FOREIGN_KEYS_DISABLED")

    table_sql_rows = connection.execute(
        """
        SELECT name, sql
        FROM sqlite_master
        WHERE type = 'table' AND name LIKE 'control_%'
        """
    ).fetchall()
    table_sql = {
        str(row["name"]): _normalise_schema_sql(str(row["sql"] or ""))
        for row in table_sql_rows
    }
    if not _REQUIRED_TABLES.issubset(table_sql):
        errors.append("CONTROL_SCHEMA_TABLE_MISSING")
        return tuple(dict.fromkeys(errors))

    for table, required_columns in _REQUIRED_COLUMNS.items():
        observed_columns = {
            str(row["name"])
            for row in connection.execute(f"PRAGMA table_info('{table}')").fetchall()
        }
        if not required_columns.issubset(observed_columns):
            errors.append("CONTROL_SCHEMA_COLUMN_MISSING")
            break

    index_rows = connection.execute(
        """
        SELECT name, tbl_name
        FROM sqlite_master
        WHERE type = 'index'
        """
    ).fetchall()
    index_tables = {str(row["name"]): str(row["tbl_name"]) for row in index_rows}
    for name, (table, columns, unique, partial) in _REQUIRED_NAMED_INDEXES.items():
        if index_tables.get(name) != table:
            errors.append("CONTROL_SCHEMA_INDEX_INVALID")
            break
        metadata = {
            str(row["name"]): row
            for row in connection.execute(f"PRAGMA index_list('{table}')").fetchall()
        }.get(name)
        if metadata is None:
            errors.append("CONTROL_SCHEMA_INDEX_INVALID")
            break
        observed_columns = tuple(
            str(row["name"])
            for row in connection.execute(f"PRAGMA index_info('{name}')").fetchall()
        )
        if (
            observed_columns != columns
            or bool(metadata["unique"]) is not unique
            or bool(metadata["partial"]) is not partial
        ):
            errors.append("CONTROL_SCHEMA_INDEX_INVALID")
            break

    required_unique_indexes = {
        "control_workspaces": {
            ("installation_scope_id", "workspace_id"),
            ("workspace_id", "installation_scope_id", "tenant_id"),
            ("tenant_id", "slug"),
            ("tenant_id",),
        },
        "control_agent_instances": {
            ("workspace_id", "profile_key"),
            ("installation_scope_id", "agent_instance_id"),
            (
                "agent_instance_id",
                "workspace_id",
                "installation_scope_id",
            ),
        },
        "control_workspace_operations": {
            (
                "installation_scope_id",
                "operation_kind",
                "idempotency_key",
            ),
            ("operation_id", "installation_scope_id"),
        },
        "control_outbox": {
            ("operation_id", "event_type", "aggregate_id"),
        },
    }
    for table, required in required_unique_indexes.items():
        observed: set[tuple[str, ...]] = set()
        for row in connection.execute(f"PRAGMA index_list('{table}')").fetchall():
            if not bool(row["unique"]):
                continue
            name = str(row["name"])
            observed.add(
                tuple(
                    str(item["name"])
                    for item in connection.execute(
                        f"PRAGMA index_info('{name}')"
                    ).fetchall()
                )
            )
        if not required.issubset(observed):
            errors.append("CONTROL_SCHEMA_UNIQUE_CONSTRAINT_INVALID")
            break

    required_foreign_keys = {
        "control_workspaces": {
            (
                "control_edition_quota",
                ("installation_scope_id",),
                ("installation_scope_id",),
            ),
        },
        "control_agent_instances": {
            (
                "control_workspaces",
                ("workspace_id", "installation_scope_id", "tenant_id"),
                ("workspace_id", "installation_scope_id", "tenant_id"),
            ),
        },
        "control_workspace_operations": {
            (
                "control_edition_quota",
                ("installation_scope_id",),
                ("installation_scope_id",),
            ),
            (
                "control_workspaces",
                ("workspace_id", "installation_scope_id"),
                ("workspace_id", "installation_scope_id"),
            ),
            (
                "control_agent_instances",
                (
                    "agent_instance_id",
                    "workspace_id",
                    "installation_scope_id",
                ),
                (
                    "agent_instance_id",
                    "workspace_id",
                    "installation_scope_id",
                ),
            ),
        },
        "control_outbox": {
            (
                "control_workspace_operations",
                ("operation_id", "installation_scope_id"),
                ("operation_id", "installation_scope_id"),
            ),
        },
    }
    for table, required in required_foreign_keys.items():
        if not required.issubset(_foreign_key_signatures(connection, table)):
            errors.append("CONTROL_SCHEMA_FOREIGN_KEY_INVALID")
            break

    quota_sql = table_sql["control_edition_quota"]
    workspace_sql = table_sql["control_workspaces"]
    agent_sql = table_sql["control_agent_instances"]
    check_tokens = (
        (
            quota_sql,
            (
                "quota_key = 'installation'",
                "workspace_count <= max_workspaces",
                "enabled_agent_count <= max_enabled_agent_instances",
            ),
        ),
        (
            workspace_sql,
            (
                "'error_after_side_effect'",
                "'purged'",
                "quota_consuming = case when status = 'purged' then 0 else 1 end",
            ),
        ),
        (
            agent_sql,
            (
                "'error_after_side_effect'",
                "'quarantined'",
                "quota_consuming = case",
                "then 1 else 0 end",
            ),
        ),
    )
    if any(any(token not in sql for token in tokens) for sql, tokens in check_tokens):
        errors.append("CONTROL_SCHEMA_CHECK_CONSTRAINT_INVALID")
    return tuple(dict.fromkeys(errors))


def _foreign_key_signatures(
    connection: sqlite3.Connection,
    table: str,
) -> set[tuple[str, tuple[str, ...], tuple[str, ...]]]:
    grouped: dict[int, list[sqlite3.Row]] = {}
    for row in connection.execute(f"PRAGMA foreign_key_list('{table}')").fetchall():
        grouped.setdefault(int(row["id"]), []).append(row)
    signatures: set[tuple[str, tuple[str, ...], tuple[str, ...]]] = set()
    for rows in grouped.values():
        ordered = sorted(rows, key=lambda item: int(item["seq"]))
        signatures.add(
            (
                str(ordered[0]["table"]),
                tuple(str(item["from"]) for item in ordered),
                tuple(str(item["to"]) for item in ordered),
            )
        )
    return signatures


def _normalise_schema_sql(value: str) -> str:
    return " ".join(value.lower().split())


def _rollback_quietly(connection: sqlite3.Connection) -> None:
    try:
        connection.execute("ROLLBACK")
    except sqlite3.Error:
        pass


def _json_object(value: str | None) -> dict[str, Any]:
    if value is None:
        return {}
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise WorkspaceControlError(
            "WORKSPACE_OPERATION_RESULT_INVALID",
            "persisted Workspace operation result is invalid",
        )
    return parsed


def _require_mapping(
    payload: dict[str, Any],
    key: str,
) -> dict[str, Any]:
    value = payload.get(key)
    if not isinstance(value, dict):
        raise WorkspaceControlError(
            "WORKSPACE_OPERATION_RESULT_INVALID",
            "persisted Workspace operation result is incomplete",
        )
    return value


def _quota_from_row(row: sqlite3.Row) -> EditionQuotaRecord:
    return EditionQuotaRecord(
        quota_key=str(row["quota_key"]),
        installation_scope_id=str(row["installation_scope_id"]),
        edition=str(row["edition"]),
        max_workspaces=int(row["max_workspaces"]),
        max_enabled_agent_instances=int(row["max_enabled_agent_instances"]),
        max_enabled_agents_per_workspace=int(row["max_enabled_agents_per_ws"]),
        workspace_count=int(row["workspace_count"]),
        enabled_agent_count=int(row["enabled_agent_count"]),
        version=int(row["version"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        reconciled_at=(
            None if row["reconciled_at"] is None else str(row["reconciled_at"])
        ),
    )


def _workspace_from_row(row: sqlite3.Row) -> WorkspaceRecord:
    return WorkspaceRecord(
        workspace_id=str(row["workspace_id"]),
        installation_scope_id=str(row["installation_scope_id"]),
        tenant_id=str(row["tenant_id"]),
        slug=str(row["slug"]),
        name=str(row["name"]),
        status=WorkspaceStatus(str(row["status"])),
        is_default=bool(row["is_default"]),
        quota_consuming=bool(row["quota_consuming"]),
        owner_subject_id=str(row["owner_subject_id"]),
        version=int(row["version"]),
        created_by=str(row["created_by"]),
        created_at=str(row["created_at"]),
        updated_by=None if row["updated_by"] is None else str(row["updated_by"]),
        updated_at=str(row["updated_at"]),
        archived_at=(None if row["archived_at"] is None else str(row["archived_at"])),
        purged_at=None if row["purged_at"] is None else str(row["purged_at"]),
    )


def _agent_from_row(row: sqlite3.Row) -> AgentInstanceRecord:
    return AgentInstanceRecord(
        agent_instance_id=str(row["agent_instance_id"]),
        installation_scope_id=str(row["installation_scope_id"]),
        tenant_id=str(row["tenant_id"]),
        workspace_id=str(row["workspace_id"]),
        project_id=str(row["project_id"]),
        profile_key=str(row["profile_key"]),
        status=AgentInstanceStatus(str(row["status"])),
        quota_consuming=bool(row["quota_consuming"]),
        config_revision_id=(
            None
            if row["config_revision_id"] is None
            else str(row["config_revision_id"])
        ),
        disabled_reason=(
            None if row["disabled_reason"] is None else str(row["disabled_reason"])
        ),
        version=int(row["version"]),
        created_by=str(row["created_by"]),
        created_at=str(row["created_at"]),
        updated_by=None if row["updated_by"] is None else str(row["updated_by"]),
        updated_at=str(row["updated_at"]),
    )


def _workspace_payload(record: WorkspaceRecord) -> dict[str, Any]:
    return {
        "workspace_id": record.workspace_id,
        "installation_scope_id": record.installation_scope_id,
        "tenant_id": record.tenant_id,
        "slug": record.slug,
        "name": record.name,
        "status": record.status.value,
        "is_default": record.is_default,
        "quota_consuming": record.quota_consuming,
        "owner_subject_id": record.owner_subject_id,
        "version": record.version,
        "created_by": record.created_by,
        "created_at": record.created_at,
        "updated_by": record.updated_by,
        "updated_at": record.updated_at,
        "archived_at": record.archived_at,
        "purged_at": record.purged_at,
    }


def _workspace_from_payload(payload: dict[str, Any]) -> WorkspaceRecord:
    return WorkspaceRecord(
        workspace_id=str(payload["workspace_id"]),
        installation_scope_id=str(payload["installation_scope_id"]),
        tenant_id=str(payload["tenant_id"]),
        slug=str(payload["slug"]),
        name=str(payload["name"]),
        status=WorkspaceStatus(str(payload["status"])),
        is_default=bool(payload["is_default"]),
        quota_consuming=bool(payload["quota_consuming"]),
        owner_subject_id=str(payload["owner_subject_id"]),
        version=int(payload["version"]),
        created_by=str(payload["created_by"]),
        created_at=str(payload["created_at"]),
        updated_by=(
            None if payload.get("updated_by") is None else str(payload["updated_by"])
        ),
        updated_at=str(payload["updated_at"]),
        archived_at=(
            None if payload.get("archived_at") is None else str(payload["archived_at"])
        ),
        purged_at=(
            None if payload.get("purged_at") is None else str(payload["purged_at"])
        ),
    )


def _agent_payload(record: AgentInstanceRecord) -> dict[str, Any]:
    return {
        "agent_instance_id": record.agent_instance_id,
        "installation_scope_id": record.installation_scope_id,
        "tenant_id": record.tenant_id,
        "workspace_id": record.workspace_id,
        "project_id": record.project_id,
        "profile_key": record.profile_key,
        "status": record.status.value,
        "quota_consuming": record.quota_consuming,
        "config_revision_id": record.config_revision_id,
        "disabled_reason": record.disabled_reason,
        "version": record.version,
        "created_by": record.created_by,
        "created_at": record.created_at,
        "updated_by": record.updated_by,
        "updated_at": record.updated_at,
    }


def _agent_from_payload(payload: dict[str, Any]) -> AgentInstanceRecord:
    return AgentInstanceRecord(
        agent_instance_id=str(payload["agent_instance_id"]),
        installation_scope_id=str(payload["installation_scope_id"]),
        tenant_id=str(payload["tenant_id"]),
        workspace_id=str(payload["workspace_id"]),
        project_id=str(payload["project_id"]),
        profile_key=str(payload["profile_key"]),
        status=AgentInstanceStatus(str(payload["status"])),
        quota_consuming=bool(payload["quota_consuming"]),
        config_revision_id=(
            None
            if payload.get("config_revision_id") is None
            else str(payload["config_revision_id"])
        ),
        disabled_reason=(
            None
            if payload.get("disabled_reason") is None
            else str(payload["disabled_reason"])
        ),
        version=int(payload["version"]),
        created_by=str(payload["created_by"]),
        created_at=str(payload["created_at"]),
        updated_by=(
            None if payload.get("updated_by") is None else str(payload["updated_by"])
        ),
        updated_at=str(payload["updated_at"]),
    )


def _bootstrap_payload(result: WorkspaceBootstrapResult) -> dict[str, Any]:
    return {
        "workspace": _workspace_payload(result.workspace),
        "agent_instances": [_agent_payload(item) for item in result.agent_instances],
    }


def _bootstrap_from_payload(
    payload: dict[str, Any],
) -> WorkspaceBootstrapResult:
    agents = payload.get("agent_instances")
    if not isinstance(agents, list) or not all(
        isinstance(item, dict) for item in agents
    ):
        raise WorkspaceControlError(
            "WORKSPACE_OPERATION_RESULT_INVALID",
            "persisted bootstrap result is incomplete",
        )
    return WorkspaceBootstrapResult(
        workspace=_workspace_from_payload(_require_mapping(payload, "workspace")),
        agent_instances=tuple(_agent_from_payload(item) for item in agents),
    )


# Compatibility spelling for early Batch 02 callers.
WorkspaceControlSQLiteRepository = SQLiteWorkspaceControlRepository
