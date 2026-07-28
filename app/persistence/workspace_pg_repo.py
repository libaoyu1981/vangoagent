"""PostgreSQL authority for persistent Workspace Control state.

This repository deliberately does not participate in the generic persistence
dual-write path.  Every mutation serializes on the installation quota row and
commits the aggregate, counters, idempotency operation, and outbox evidence in
one PostgreSQL transaction.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import psycopg2
import psycopg2.extras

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
    canonical_request_hash,
    new_agent_instance_id,
    new_installation_scope_id,
    new_operation_id,
    new_outbox_id,
    new_workspace_id,
    utc_now_iso,
)

from .pg_repo import PgConnectionPool
from .workspace_migrations import WORKSPACE_CONTROL_MIGRATIONS


WORKSPACE_CONTROL_MIGRATION_LOCK = (1_448_711_751, 1_465_075_505)
_REQUIRED_TABLES = (
    "control_schema_migrations",
    "control_edition_quota",
    "control_workspaces",
    "control_agent_instances",
    "control_workspace_operations",
    "control_outbox",
)


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _json_mapping(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, str):
        import json

        decoded = json.loads(value)
        return dict(decoded) if isinstance(decoded, Mapping) else {}
    return dict(value) if isinstance(value, Mapping) else {}


def _workspace_from_row(row: Mapping[str, Any]) -> WorkspaceRecord:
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
        created_at=_iso(row["created_at"]) or "",
        updated_by=(
            str(row["updated_by"]) if row.get("updated_by") is not None else None
        ),
        updated_at=_iso(row["updated_at"]) or "",
        archived_at=_iso(row.get("archived_at")),
        purged_at=_iso(row.get("purged_at")),
    )


def _agent_from_row(row: Mapping[str, Any]) -> AgentInstanceRecord:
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
            str(row["config_revision_id"])
            if row.get("config_revision_id") is not None
            else None
        ),
        disabled_reason=(
            str(row["disabled_reason"])
            if row.get("disabled_reason") is not None
            else None
        ),
        version=int(row["version"]),
        created_by=str(row["created_by"]),
        created_at=_iso(row["created_at"]) or "",
        updated_by=(
            str(row["updated_by"]) if row.get("updated_by") is not None else None
        ),
        updated_at=_iso(row["updated_at"]) or "",
    )


def _quota_from_row(row: Mapping[str, Any]) -> EditionQuotaRecord:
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
        created_at=_iso(row["created_at"]) or "",
        updated_at=_iso(row["updated_at"]) or "",
        reconciled_at=_iso(row.get("reconciled_at")),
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


class PostgresWorkspaceControlRepository:
    """PostgreSQL implementation of ``WorkspaceControlRepository``."""

    def __init__(
        self,
        pool: PgConnectionPool | str,
        *,
        fault_injector: Callable[[str], None] | None = None,
        ensure_schema: bool = True,
    ):
        self.pool = (
            pool if isinstance(pool, PgConnectionPool) else PgConnectionPool(pool)
        )
        self._fault_injector = fault_injector
        if ensure_schema:
            self.ensure_schema()

    def _fault(self, stage: str) -> None:
        if self._fault_injector is not None:
            self._fault_injector(stage)

    @contextmanager
    def _transaction(self) -> Iterator[Any]:
        with self.pool.connection() as connection:
            original_autocommit = connection.autocommit
            connection.autocommit = False
            try:
                with connection.cursor() as cursor:
                    yield cursor
                connection.commit()
            except Exception:
                connection.rollback()
                raise
            finally:
                connection.autocommit = original_autocommit

    @staticmethod
    @contextmanager
    def _mutation_savepoint(cursor: Any) -> Iterator[None]:
        """Discard partial domain writes before recording a rejection."""

        cursor.execute("SAVEPOINT workspace_control_domain_mutation")
        try:
            yield
        except WorkspaceControlError:
            cursor.execute("ROLLBACK TO SAVEPOINT workspace_control_domain_mutation")
            cursor.execute("RELEASE SAVEPOINT workspace_control_domain_mutation")
            raise
        else:
            cursor.execute("RELEASE SAVEPOINT workspace_control_domain_mutation")

    def ensure_schema(self) -> None:
        try:
            self._ensure_schema_impl()
        except psycopg2.Error:
            raise self._storage_error() from None

    def _ensure_schema_impl(self) -> None:
        """Apply expand-only migrations under a fixed advisory xact lock."""

        with self.pool.connection() as connection:
            original_autocommit = connection.autocommit
            connection.autocommit = False
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT pg_advisory_xact_lock(%s, %s)",
                        WORKSPACE_CONTROL_MIGRATION_LOCK,
                    )
                    cursor.execute(
                        """
                        CREATE TABLE IF NOT EXISTS control_schema_migrations (
                            version INTEGER PRIMARY KEY,
                            name TEXT NOT NULL,
                            checksum TEXT NOT NULL,
                            applied_at TIMESTAMPTZ NOT NULL
                        )
                        """
                    )
                    cursor.execute(
                        """
                        SELECT version, name, checksum
                        FROM control_schema_migrations
                        ORDER BY version
                        """
                    )
                    applied = {
                        int(row["version"]): (
                            str(row["name"]),
                            str(row["checksum"]),
                        )
                        for row in cursor.fetchall()
                    }
                    known_versions = {
                        migration.version for migration in WORKSPACE_CONTROL_MIGRATIONS
                    }
                    unknown = sorted(set(applied) - known_versions)
                    if unknown:
                        raise WorkspaceControlError(
                            "CONTROL_SCHEMA_VERSION_UNSUPPORTED",
                            "workspace control schema is newer than this runtime",
                        )
                    for migration in WORKSPACE_CONTROL_MIGRATIONS:
                        existing = applied.get(migration.version)
                        if existing is not None:
                            if existing != (
                                migration.name,
                                migration.checksum,
                            ):
                                raise WorkspaceControlError(
                                    "CONTROL_SCHEMA_CHECKSUM_MISMATCH",
                                    "workspace control migration checksum changed",
                                )
                            continue
                        cursor.execute(migration.postgres_sql)
                        cursor.execute(
                            """
                            INSERT INTO control_schema_migrations(
                                version, name, checksum, applied_at
                            ) VALUES(%s, %s, %s, %s)
                            """,
                            (
                                migration.version,
                                migration.name,
                                migration.checksum,
                                utc_now_iso(),
                            ),
                        )
                    if not self._schema_shape_valid(cursor):
                        raise WorkspaceControlError(
                            "CONTROL_SCHEMA_INTEGRITY_FAILED",
                            "workspace control schema constraints are incomplete",
                        )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
            finally:
                connection.autocommit = original_autocommit

    def bootstrap_default(
        self,
        command: WorkspaceBootstrapCommand,
        quota_snapshot: EditionQuotaSnapshot,
        catalog: AgentCatalogPolicy,
    ) -> WorkspaceBootstrapResult:
        kind = WorkspaceOperationKind.BOOTSTRAP_DEFAULT
        request_hash = canonical_request_hash(command)
        result: WorkspaceBootstrapResult | None = None
        rejection: WorkspaceControlError | None = None
        try:
            with self._transaction() as cursor:
                quota = self._lock_or_initialize_quota(cursor, quota_snapshot)
                operation = self._operation_row(
                    cursor,
                    quota.installation_scope_id,
                    kind,
                    command.idempotency_key,
                )
                if operation is not None:
                    result, rejection = self._replay_bootstrap(
                        cursor,
                        operation,
                        request_hash,
                    )
                else:
                    try:
                        with self._mutation_savepoint(cursor):
                            self._require_snapshot(quota, quota_snapshot)
                            self._assert_structural_integrity(cursor, quota)
                            self._assert_catalog_integrity(
                                cursor,
                                quota.installation_scope_id,
                                catalog,
                            )
                            result = self._bootstrap_locked(
                                cursor,
                                command,
                                quota,
                                quota_snapshot,
                                catalog,
                                request_hash,
                            )
                    except WorkspaceControlError as exc:
                        self._insert_rejected_operation(
                            cursor,
                            quota,
                            kind,
                            command.idempotency_key,
                            request_hash,
                            command.actor.subject_id,
                            command.actor.tenant_id,
                            quota_snapshot,
                            exc,
                        )
                        rejection = exc
        except psycopg2.IntegrityError as exc:
            raise self._constraint_error(exc) from None
        except psycopg2.Error:
            raise self._storage_error() from None
        if rejection is not None:
            raise rejection
        if result is None:
            raise WorkspaceControlError(
                "WORKSPACE_OPERATION_RESULT_MISSING",
                "bootstrap operation did not produce a result",
            )
        return result

    def create_workspace(
        self,
        command: CreateWorkspaceCommand,
        quota_snapshot: EditionQuotaSnapshot,
    ) -> WorkspaceRecord:
        kind = WorkspaceOperationKind.CREATE_WORKSPACE
        request_hash = canonical_request_hash(command)
        result: WorkspaceRecord | None = None
        rejection: WorkspaceControlError | None = None
        try:
            with self._transaction() as cursor:
                quota = self._lock_or_initialize_quota(cursor, quota_snapshot)
                operation = self._operation_row(
                    cursor,
                    quota.installation_scope_id,
                    kind,
                    command.idempotency_key,
                )
                if operation is not None:
                    result, rejection = self._replay_workspace(
                        cursor,
                        operation,
                        request_hash,
                    )
                else:
                    try:
                        with self._mutation_savepoint(cursor):
                            self._require_snapshot(quota, quota_snapshot)
                            self._assert_structural_integrity(cursor, quota)
                            result = self._create_workspace_locked(
                                cursor,
                                command,
                                quota,
                                quota_snapshot,
                                request_hash,
                            )
                    except WorkspaceControlError as exc:
                        self._insert_rejected_operation(
                            cursor,
                            quota,
                            kind,
                            command.idempotency_key,
                            request_hash,
                            command.actor.subject_id,
                            command.actor.tenant_id,
                            quota_snapshot,
                            exc,
                        )
                        rejection = exc
        except psycopg2.IntegrityError as exc:
            raise self._constraint_error(exc) from None
        except psycopg2.Error:
            raise self._storage_error() from None
        if rejection is not None:
            raise rejection
        if result is None:
            raise WorkspaceControlError(
                "WORKSPACE_OPERATION_RESULT_MISSING",
                "create Workspace operation did not produce a result",
            )
        return result

    def update_workspace(
        self,
        command: UpdateWorkspaceCommand,
        quota_snapshot: EditionQuotaSnapshot,
    ) -> WorkspaceRecord:
        kind = WorkspaceOperationKind.UPDATE_WORKSPACE
        request_hash = canonical_request_hash(command)
        result: WorkspaceRecord | None = None
        rejection: WorkspaceControlError | None = None
        try:
            with self._transaction() as cursor:
                quota = self._lock_quota(cursor)
                if quota is None:
                    raise WorkspaceControlError(
                        "WORKSPACE_CONTROL_UNINITIALIZED",
                        "workspace control is not initialized",
                    )
                operation = self._operation_row(
                    cursor,
                    quota.installation_scope_id,
                    kind,
                    command.idempotency_key,
                )
                if operation is not None:
                    result, rejection = self._replay_workspace(
                        cursor,
                        operation,
                        request_hash,
                    )
                else:
                    try:
                        with self._mutation_savepoint(cursor):
                            self._require_snapshot(quota, quota_snapshot)
                            result = self._update_workspace_locked(
                                cursor,
                                command,
                                quota,
                                quota_snapshot,
                                request_hash,
                            )
                    except WorkspaceControlError as exc:
                        self._insert_rejected_operation(
                            cursor,
                            quota,
                            kind,
                            command.idempotency_key,
                            request_hash,
                            command.actor.subject_id,
                            command.actor.tenant_id,
                            quota_snapshot,
                            exc,
                        )
                        rejection = exc
        except psycopg2.IntegrityError as exc:
            raise self._constraint_error(exc) from None
        except psycopg2.Error:
            raise self._storage_error() from None
        if rejection is not None:
            raise rejection
        if result is None:
            raise WorkspaceControlError(
                "WORKSPACE_OPERATION_RESULT_MISSING",
                "update Workspace operation did not produce a result",
            )
        return result

    def enable_agent(
        self,
        command: EnableAgentCommand,
        quota_snapshot: EditionQuotaSnapshot,
        catalog: AgentCatalogPolicy,
    ) -> AgentInstanceRecord:
        kind = WorkspaceOperationKind.ENABLE_AGENT
        request_hash = canonical_request_hash(command)
        result: AgentInstanceRecord | None = None
        rejection: WorkspaceControlError | None = None
        try:
            with self._transaction() as cursor:
                quota = self._lock_or_initialize_quota(cursor, quota_snapshot)
                operation = self._operation_row(
                    cursor,
                    quota.installation_scope_id,
                    kind,
                    command.idempotency_key,
                )
                if operation is not None:
                    result, rejection = self._replay_agent(
                        cursor,
                        operation,
                        request_hash,
                    )
                else:
                    try:
                        with self._mutation_savepoint(cursor):
                            self._require_snapshot(quota, quota_snapshot)
                            self._assert_structural_integrity(cursor, quota)
                            self._assert_catalog_integrity(
                                cursor,
                                quota.installation_scope_id,
                                catalog,
                            )
                            entry = catalog.resolve(command.profile_key)
                            result = self._enable_agent_locked(
                                cursor,
                                command,
                                quota,
                                quota_snapshot,
                                entry.project_id,
                                request_hash,
                            )
                    except WorkspaceControlError as exc:
                        self._insert_rejected_operation(
                            cursor,
                            quota,
                            kind,
                            command.idempotency_key,
                            request_hash,
                            command.actor.subject_id,
                            command.actor.tenant_id,
                            quota_snapshot,
                            exc,
                        )
                        rejection = exc
        except psycopg2.IntegrityError as exc:
            raise self._constraint_error(exc) from None
        except psycopg2.Error:
            raise self._storage_error() from None
        if rejection is not None:
            raise rejection
        if result is None:
            raise WorkspaceControlError(
                "WORKSPACE_OPERATION_RESULT_MISSING",
                "enable Agent operation did not produce a result",
            )
        return result

    def disable_agent(
        self,
        command: DisableAgentCommand,
        quota_snapshot: EditionQuotaSnapshot,
    ) -> AgentInstanceRecord:
        kind = WorkspaceOperationKind.DISABLE_AGENT
        request_hash = canonical_request_hash(command)
        result: AgentInstanceRecord | None = None
        rejection: WorkspaceControlError | None = None
        try:
            with self._transaction() as cursor:
                quota = self._lock_quota(cursor)
                if quota is None:
                    raise WorkspaceControlError(
                        "WORKSPACE_CONTROL_UNINITIALIZED",
                        "workspace control is not initialized",
                    )
                operation = self._operation_row(
                    cursor,
                    quota.installation_scope_id,
                    kind,
                    command.idempotency_key,
                )
                if operation is not None:
                    result, rejection = self._replay_agent(
                        cursor,
                        operation,
                        request_hash,
                    )
                else:
                    try:
                        with self._mutation_savepoint(cursor):
                            result = self._disable_agent_locked(
                                cursor,
                                command,
                                quota,
                                quota_snapshot,
                                request_hash,
                            )
                    except WorkspaceControlError as exc:
                        self._insert_rejected_operation(
                            cursor,
                            quota,
                            kind,
                            command.idempotency_key,
                            request_hash,
                            command.actor.subject_id,
                            command.actor.tenant_id,
                            quota_snapshot,
                            exc,
                        )
                        rejection = exc
        except psycopg2.IntegrityError as exc:
            raise self._constraint_error(exc) from None
        except psycopg2.Error:
            raise self._storage_error() from None
        if rejection is not None:
            raise rejection
        if result is None:
            raise WorkspaceControlError(
                "WORKSPACE_OPERATION_RESULT_MISSING",
                "disable Agent operation did not produce a result",
            )
        return result

    def get_quota(self) -> EditionQuotaRecord | None:
        row = self._fetch_one(
            """
            SELECT *
            FROM control_edition_quota
            WHERE quota_key = 'installation'
            """
        )
        return _quota_from_row(row) if row is not None else None

    def get_workspace(self, workspace_id: str) -> WorkspaceRecord | None:
        row = self._fetch_one(
            """
            SELECT *
            FROM control_workspaces
            WHERE workspace_id = %s
            """,
            (workspace_id,),
        )
        return _workspace_from_row(row) if row is not None else None

    def get_default_workspace(self, tenant_id: str) -> WorkspaceRecord | None:
        row = self._fetch_one(
            """
            SELECT *
            FROM control_workspaces
            WHERE tenant_id = %s
              AND is_default
              AND status <> 'purged'
            ORDER BY created_at, workspace_id
            LIMIT 1
            """,
            (tenant_id,),
        )
        return _workspace_from_row(row) if row is not None else None

    def list_workspaces(
        self,
        *,
        tenant_id: str | None = None,
    ) -> tuple[WorkspaceRecord, ...]:
        sql = "SELECT * FROM control_workspaces"
        parameters: tuple[Any, ...] = ()
        if tenant_id is not None:
            sql += " WHERE tenant_id = %s"
            parameters = (tenant_id,)
        sql += " ORDER BY created_at, workspace_id"
        return tuple(
            _workspace_from_row(row) for row in self._fetch_all(sql, parameters)
        )

    def get_agent_instance(
        self,
        agent_instance_id: str,
    ) -> AgentInstanceRecord | None:
        row = self._fetch_one(
            """
            SELECT *
            FROM control_agent_instances
            WHERE agent_instance_id = %s
            """,
            (agent_instance_id,),
        )
        return _agent_from_row(row) if row is not None else None

    def list_agent_instances(
        self,
        workspace_id: str,
    ) -> tuple[AgentInstanceRecord, ...]:
        return tuple(
            _agent_from_row(row)
            for row in self._fetch_all(
                """
                SELECT *
                FROM control_agent_instances
                WHERE workspace_id = %s
                ORDER BY profile_key, agent_instance_id
                """,
                (workspace_id,),
            )
        )

    def integrity_report(
        self,
        quota_snapshot: EditionQuotaSnapshot | None = None,
        catalog: AgentCatalogPolicy | None = None,
    ) -> WorkspaceIntegrityReport:
        try:
            return self._integrity_report_impl(quota_snapshot, catalog)
        except psycopg2.Error:
            raise self._storage_error() from None

    def _integrity_report_impl(
        self,
        quota_snapshot: EditionQuotaSnapshot | None,
        catalog: AgentCatalogPolicy | None,
    ) -> WorkspaceIntegrityReport:
        schema_errors = self._schema_errors()
        if schema_errors:
            return WorkspaceIntegrityReport(
                initialized=False,
                schema_ok=False,
                quota_ok=False,
                relationships_ok=False,
                default_workspace_present=False,
                increase_operations_allowed=False,
                error_codes=tuple(schema_errors),
            )
        with self.pool.connection() as connection:
            original_autocommit = connection.autocommit
            connection.autocommit = False
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                    quota_row = self._quota_row(
                        cursor,
                        for_update=False,
                        for_share=False,
                    )
                    if quota_row is None:
                        cursor.execute(
                            """
                            SELECT
                                (SELECT COUNT(*) FROM control_workspaces)
                                + (SELECT COUNT(*) FROM control_agent_instances)
                                + (
                                    SELECT COUNT(*)
                                    FROM control_workspace_operations
                                )
                                + (SELECT COUNT(*) FROM control_outbox)
                                AS orphan_count,
                                (
                                    SELECT COUNT(*)
                                    FROM control_workspaces
                                    WHERE quota_consuming
                                ) AS workspace_count,
                                (
                                    SELECT COUNT(*)
                                    FROM control_agent_instances
                                    WHERE quota_consuming
                                ) AS enabled_count
                            """
                        )
                        orphan = cursor.fetchone()
                        orphan_count = int(orphan["orphan_count"] or 0)
                        connection.commit()
                        return WorkspaceIntegrityReport(
                            initialized=False,
                            schema_ok=True,
                            quota_ok=orphan_count == 0,
                            relationships_ok=orphan_count == 0,
                            default_workspace_present=False,
                            increase_operations_allowed=orphan_count == 0,
                            error_codes=(
                                ("CONTROL_QUOTA_AUTHORITY_MISSING",)
                                if orphan_count
                                else ()
                            ),
                            observed_workspace_count=int(
                                orphan["workspace_count"] or 0
                            ),
                            observed_enabled_agent_count=int(
                                orphan["enabled_count"] or 0
                            ),
                        )
                    quota = _quota_from_row(quota_row)
                    report = self._integrity_report_locked(
                        cursor,
                        quota,
                        quota_snapshot,
                        catalog,
                    )
                connection.commit()
                return report
            except Exception:
                connection.rollback()
                raise
            finally:
                connection.autocommit = original_autocommit

    def _bootstrap_locked(
        self,
        cursor: Any,
        command: WorkspaceBootstrapCommand,
        quota: EditionQuotaRecord,
        quota_snapshot: EditionQuotaSnapshot,
        catalog: AgentCatalogPolicy,
        request_hash: str,
    ) -> WorkspaceBootstrapResult:
        expected_catalog = {
            entry.profile_key: entry.project_id for entry in catalog.entries
        }
        if len(expected_catalog) > quota.max_enabled_agent_instances:
            raise WorkspaceControlError(
                "COMMUNITY_AGENT_ENABLE_LIMIT_EXCEEDED",
                "default Agent set exceeds the installation enabled limit",
            )
        if len(expected_catalog) > quota.max_enabled_agents_per_workspace:
            raise WorkspaceControlError(
                "COMMUNITY_WORKSPACE_AGENT_LIMIT_EXCEEDED",
                "default Agent set exceeds the Workspace enabled limit",
            )

        cursor.execute(
            """
            SELECT *
            FROM control_workspaces
            WHERE installation_scope_id = %s
            ORDER BY created_at, workspace_id
            FOR UPDATE
            """,
            (quota.installation_scope_id,),
        )
        workspaces = [dict(row) for row in cursor.fetchall()]
        if workspaces:
            if len(workspaces) != 1:
                raise WorkspaceControlError(
                    "COMMUNITY_BOOTSTRAP_INTEGRITY_ERROR",
                    "existing Workspace state is not a complete default aggregate",
                )
            workspace = _workspace_from_row(workspaces[0])
            if (
                workspace.tenant_id != command.actor.tenant_id
                or not workspace.is_default
                or workspace.slug != command.slug
                or workspace.status is not WorkspaceStatus.ACTIVE
                or workspace.installation_scope_id != quota.installation_scope_id
            ):
                raise WorkspaceControlError(
                    "COMMUNITY_BOOTSTRAP_INTEGRITY_ERROR",
                    "existing Workspace does not match the trusted bootstrap identity",
                )
            cursor.execute(
                """
                SELECT *
                FROM control_agent_instances
                WHERE workspace_id = %s
                ORDER BY profile_key, agent_instance_id
                FOR UPDATE
                """,
                (workspace.workspace_id,),
            )
            agents = tuple(_agent_from_row(dict(row)) for row in cursor.fetchall())
            by_profile = {agent.profile_key: agent for agent in agents}
            if len(agents) != len(expected_catalog) or set(by_profile) != set(
                expected_catalog
            ):
                raise WorkspaceControlError(
                    "COMMUNITY_BOOTSTRAP_INTEGRITY_ERROR",
                    "existing Agent set is not the complete trusted bootstrap set",
                )
            ordered_agents: list[AgentInstanceRecord] = []
            for entry in catalog.entries:
                agent = by_profile[entry.profile_key]
                if (
                    agent.workspace_id != workspace.workspace_id
                    or agent.tenant_id != workspace.tenant_id
                    or agent.installation_scope_id != workspace.installation_scope_id
                    or agent.project_id != entry.project_id
                    or agent.status
                    not in {
                        AgentInstanceStatus.ENABLED,
                        AgentInstanceStatus.DISABLED,
                    }
                ):
                    raise WorkspaceControlError(
                        "COMMUNITY_BOOTSTRAP_INTEGRITY_ERROR",
                        "existing Agent set does not match the trusted runtime aggregate",
                    )
                ordered_agents.append(agent)
            agents = tuple(ordered_agents)
            operation_id = self._insert_success_operation(
                cursor,
                quota,
                WorkspaceOperationKind.BOOTSTRAP_DEFAULT,
                command.idempotency_key,
                request_hash,
                command.actor.subject_id,
                command.actor.tenant_id,
                quota_snapshot,
                workspace.workspace_id,
                None,
                {
                    "workspace": _workspace_payload(workspace),
                    "agent_instances": [_agent_payload(agent) for agent in agents],
                },
            )
            self._fault("after_operation_insert")
            self._fault("before_outbox_insert")
            self._insert_outbox(
                cursor,
                quota.installation_scope_id,
                operation_id,
                "workspace.bootstrap.completed",
                "workspace",
                workspace.workspace_id,
                {
                    "workspace_id": workspace.workspace_id,
                    "agent_instance_ids": [agent.agent_instance_id for agent in agents],
                    "changed": False,
                },
            )
            return WorkspaceBootstrapResult(
                workspace=workspace,
                agent_instances=agents,
                replayed=False,
            )

        if quota.workspace_count + 1 > quota.max_workspaces:
            raise WorkspaceControlError(
                "COMMUNITY_WORKSPACE_LIMIT_EXCEEDED",
                "this edition cannot create another Workspace",
            )
        if (
            quota.enabled_agent_count + len(expected_catalog)
            > quota.max_enabled_agent_instances
        ):
            raise WorkspaceControlError(
                "COMMUNITY_AGENT_ENABLE_LIMIT_EXCEEDED",
                "default Agent set exceeds the installation enabled limit",
            )

        now = utc_now_iso()
        workspace_id = new_workspace_id()
        cursor.execute(
            """
            INSERT INTO control_workspaces(
                workspace_id, installation_scope_id, tenant_id, slug, name,
                status, is_default, quota_consuming, owner_subject_id,
                version, created_by, created_at, updated_by, updated_at
            ) VALUES(
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                1, %s, %s, %s, %s
            )
            """,
            (
                workspace_id,
                quota.installation_scope_id,
                command.actor.tenant_id,
                command.slug,
                command.name,
                WorkspaceStatus.ACTIVE.value,
                True,
                True,
                command.actor.subject_id,
                command.actor.subject_id,
                now,
                command.actor.subject_id,
                now,
            ),
        )
        self._fault("after_workspace_insert")

        agent_ids: list[str] = []
        for entry in catalog.entries:
            agent_instance_id = new_agent_instance_id()
            agent_ids.append(agent_instance_id)
            cursor.execute(
                """
                INSERT INTO control_agent_instances(
                    agent_instance_id, installation_scope_id, tenant_id,
                    workspace_id, project_id, profile_key, status,
                    quota_consuming, config_revision_id, disabled_reason,
                    version, created_by, created_at, updated_by, updated_at
                ) VALUES(
                    %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, NULL, NULL,
                    1, %s, %s, %s, %s
                )
                """,
                (
                    agent_instance_id,
                    quota.installation_scope_id,
                    command.actor.tenant_id,
                    workspace_id,
                    entry.project_id,
                    entry.profile_key,
                    AgentInstanceStatus.ENABLED.value,
                    True,
                    command.actor.subject_id,
                    now,
                    command.actor.subject_id,
                    now,
                ),
            )
            self._fault("after_agent_insert")

        cursor.execute(
            """
            UPDATE control_edition_quota
            SET workspace_count = workspace_count + 1,
                enabled_agent_count = enabled_agent_count + %s,
                version = version + 1,
                updated_at = %s
            WHERE quota_key = 'installation'
            """,
            (len(agent_ids), now),
        )
        self._fault("after_counter_update")
        workspace = self._workspace_by_id(cursor, workspace_id)
        agents = self._agents_by_ids(cursor, agent_ids)
        operation_id = self._insert_success_operation(
            cursor,
            quota,
            WorkspaceOperationKind.BOOTSTRAP_DEFAULT,
            command.idempotency_key,
            request_hash,
            command.actor.subject_id,
            command.actor.tenant_id,
            quota_snapshot,
            workspace_id,
            None,
            {
                "workspace": _workspace_payload(workspace),
                "agent_instances": [_agent_payload(agent) for agent in agents],
            },
        )
        self._fault("after_operation_insert")
        self._fault("before_outbox_insert")
        self._insert_outbox(
            cursor,
            quota.installation_scope_id,
            operation_id,
            "workspace.bootstrap.completed",
            "workspace",
            workspace_id,
            {
                "workspace_id": workspace_id,
                "agent_instance_ids": agent_ids,
                "changed": True,
            },
        )
        return WorkspaceBootstrapResult(
            workspace=workspace,
            agent_instances=agents,
            replayed=False,
        )

    def _create_workspace_locked(
        self,
        cursor: Any,
        command: CreateWorkspaceCommand,
        quota: EditionQuotaRecord,
        quota_snapshot: EditionQuotaSnapshot,
        request_hash: str,
    ) -> WorkspaceRecord:
        cursor.execute(
            """
            SELECT workspace_id
            FROM control_workspaces
            WHERE tenant_id = %s
              AND slug = %s
              AND status <> 'purged'
            FOR UPDATE
            """,
            (command.actor.tenant_id, command.slug),
        )
        if cursor.fetchone() is not None:
            raise WorkspaceControlError(
                "WORKSPACE_SLUG_CONFLICT",
                "a live Workspace already uses this slug",
            )
        if command.is_default:
            cursor.execute(
                """
                SELECT workspace_id
                FROM control_workspaces
                WHERE tenant_id = %s
                  AND is_default
                  AND status <> 'purged'
                FOR UPDATE
                """,
                (command.actor.tenant_id,),
            )
            if cursor.fetchone() is not None:
                raise WorkspaceControlError(
                    "WORKSPACE_DEFAULT_CONFLICT",
                    "this tenant already has a default Workspace",
                )
        if quota.workspace_count + 1 > quota.max_workspaces:
            raise WorkspaceControlError(
                "COMMUNITY_WORKSPACE_LIMIT_EXCEEDED",
                "this edition cannot create another Workspace",
            )

        workspace_id = new_workspace_id()
        now = utc_now_iso()
        cursor.execute(
            """
            INSERT INTO control_workspaces(
                workspace_id, installation_scope_id, tenant_id, slug, name,
                status, is_default, quota_consuming, owner_subject_id,
                version, created_by, created_at, updated_by, updated_at
            ) VALUES(
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                1, %s, %s, %s, %s
            )
            """,
            (
                workspace_id,
                quota.installation_scope_id,
                command.actor.tenant_id,
                command.slug,
                command.name,
                WorkspaceStatus.ACTIVE.value,
                bool(command.is_default),
                True,
                command.actor.subject_id,
                command.actor.subject_id,
                now,
                command.actor.subject_id,
                now,
            ),
        )
        self._fault("after_workspace_insert")
        cursor.execute(
            """
            UPDATE control_edition_quota
            SET workspace_count = workspace_count + 1,
                version = version + 1,
                updated_at = %s
            WHERE quota_key = 'installation'
            """,
            (now,),
        )
        self._fault("after_counter_update")
        workspace = self._workspace_by_id(cursor, workspace_id)
        operation_id = self._insert_success_operation(
            cursor,
            quota,
            WorkspaceOperationKind.CREATE_WORKSPACE,
            command.idempotency_key,
            request_hash,
            command.actor.subject_id,
            command.actor.tenant_id,
            quota_snapshot,
            workspace_id,
            None,
            {"workspace": _workspace_payload(workspace)},
        )
        self._fault("after_operation_insert")
        self._fault("before_outbox_insert")
        self._insert_outbox(
            cursor,
            quota.installation_scope_id,
            operation_id,
            "workspace.created",
            "workspace",
            workspace_id,
            {"workspace_id": workspace_id, "changed": True},
        )
        return workspace

    def _update_workspace_locked(
        self,
        cursor: Any,
        command: UpdateWorkspaceCommand,
        quota: EditionQuotaRecord,
        quota_snapshot: EditionQuotaSnapshot,
        request_hash: str,
    ) -> WorkspaceRecord:
        cursor.execute(
            """
            SELECT *
            FROM control_workspaces
            WHERE workspace_id = %s
            FOR UPDATE
            """,
            (command.workspace_id,),
        )
        workspace_row = cursor.fetchone()
        if workspace_row is None:
            raise WorkspaceControlError(
                "WORKSPACE_NOT_FOUND",
                "Workspace was not found",
            )
        workspace = _workspace_from_row(dict(workspace_row))
        if workspace.tenant_id != command.actor.tenant_id:
            raise WorkspaceControlError(
                "WORKSPACE_TENANT_MISMATCH",
                "actor tenant does not own the Workspace",
            )
        if workspace.installation_scope_id != quota.installation_scope_id:
            raise WorkspaceControlError(
                "WORKSPACE_INSTALLATION_SCOPE_MISMATCH",
                "Workspace belongs to another installation scope",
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
            cursor.execute(
                """
                UPDATE control_workspaces
                SET name = %s,
                    version = version + 1,
                    updated_by = %s,
                    updated_at = %s
                WHERE workspace_id = %s
                  AND installation_scope_id = %s
                  AND tenant_id = %s
                  AND is_default
                  AND status = 'active'
                  AND version = %s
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
            workspace = self._workspace_by_id(cursor, workspace.workspace_id)

        operation_id = self._insert_success_operation(
            cursor,
            quota,
            WorkspaceOperationKind.UPDATE_WORKSPACE,
            command.idempotency_key,
            request_hash,
            command.actor.subject_id,
            command.actor.tenant_id,
            quota_snapshot,
            workspace.workspace_id,
            None,
            {"workspace": _workspace_payload(workspace)},
        )
        self._fault("after_operation_insert")
        self._fault("before_outbox_insert")
        self._insert_outbox(
            cursor,
            quota.installation_scope_id,
            operation_id,
            "workspace.updated",
            "workspace",
            workspace.workspace_id,
            {
                "workspace_id": workspace.workspace_id,
                "changed": changed,
            },
        )
        return workspace

    def _enable_agent_locked(
        self,
        cursor: Any,
        command: EnableAgentCommand,
        quota: EditionQuotaRecord,
        quota_snapshot: EditionQuotaSnapshot,
        project_id: str,
        request_hash: str,
    ) -> AgentInstanceRecord:
        cursor.execute(
            """
            SELECT *
            FROM control_workspaces
            WHERE workspace_id = %s
            FOR UPDATE
            """,
            (command.workspace_id,),
        )
        workspace_row = cursor.fetchone()
        if workspace_row is None:
            raise WorkspaceControlError(
                "WORKSPACE_NOT_FOUND",
                "Workspace was not found",
            )
        workspace = _workspace_from_row(dict(workspace_row))
        if workspace.tenant_id != command.actor.tenant_id:
            raise WorkspaceControlError(
                "WORKSPACE_TENANT_MISMATCH",
                "actor tenant does not own the Workspace",
            )
        if workspace.installation_scope_id != quota.installation_scope_id:
            raise WorkspaceControlError(
                "WORKSPACE_INSTALLATION_SCOPE_MISMATCH",
                "Workspace belongs to another installation scope",
            )
        if workspace.status is not WorkspaceStatus.ACTIVE:
            raise WorkspaceControlError(
                "WORKSPACE_NOT_ACTIVE",
                "Agent instances can only be enabled in an active Workspace",
            )

        cursor.execute(
            """
            SELECT *
            FROM control_agent_instances
            WHERE workspace_id = %s AND profile_key = %s
            FOR UPDATE
            """,
            (workspace.workspace_id, command.profile_key),
        )
        existing_row = cursor.fetchone()
        existing = (
            _agent_from_row(dict(existing_row)) if existing_row is not None else None
        )
        if existing is not None:
            if (
                existing.tenant_id != command.actor.tenant_id
                or existing.installation_scope_id != quota.installation_scope_id
            ):
                raise WorkspaceControlError(
                    "AGENT_PARENT_BINDING_MISMATCH",
                    "Agent Instance parent binding is invalid",
                )
            if existing.project_id != project_id:
                raise WorkspaceControlError(
                    "AGENT_CATALOG_BINDING_MISMATCH",
                    "Agent Instance Project binding is not trusted",
                )
            if (
                command.expected_version is not None
                and command.expected_version != existing.version
            ):
                raise WorkspaceControlError(
                    "AGENT_VERSION_CONFLICT",
                    "Agent Instance version does not match",
                )
            if existing.status is AgentInstanceStatus.ENABLED:
                operation_id = self._insert_success_operation(
                    cursor,
                    quota,
                    WorkspaceOperationKind.ENABLE_AGENT,
                    command.idempotency_key,
                    request_hash,
                    command.actor.subject_id,
                    command.actor.tenant_id,
                    quota_snapshot,
                    workspace.workspace_id,
                    existing.agent_instance_id,
                    {"agent": _agent_payload(existing)},
                )
                self._fault("after_operation_insert")
                self._fault("before_outbox_insert")
                self._insert_outbox(
                    cursor,
                    quota.installation_scope_id,
                    operation_id,
                    "agent.enabled",
                    "agent_instance",
                    existing.agent_instance_id,
                    {
                        "workspace_id": workspace.workspace_id,
                        "agent_instance_id": existing.agent_instance_id,
                        "profile_key": existing.profile_key,
                        "changed": False,
                    },
                )
                return existing
            if existing.quota_consuming:
                raise WorkspaceControlError(
                    "AGENT_STATE_CONFLICT",
                    "Agent Instance is in a transitional or repair-required state",
                )
        elif command.expected_version is not None:
            raise WorkspaceControlError(
                "AGENT_VERSION_CONFLICT",
                "expected Agent version was supplied for a missing instance",
            )

        if quota.enabled_agent_count + 1 > quota.max_enabled_agent_instances:
            raise WorkspaceControlError(
                "COMMUNITY_AGENT_ENABLE_LIMIT_EXCEEDED",
                "this edition cannot enable another Agent Instance",
            )
        cursor.execute(
            """
            SELECT COUNT(*) AS count
            FROM control_agent_instances
            WHERE workspace_id = %s AND quota_consuming
            """,
            (workspace.workspace_id,),
        )
        workspace_enabled_count = int(cursor.fetchone()["count"])
        if workspace_enabled_count + 1 > quota.max_enabled_agents_per_workspace:
            raise WorkspaceControlError(
                "COMMUNITY_WORKSPACE_AGENT_LIMIT_EXCEEDED",
                "this Workspace cannot enable another Agent Instance",
            )

        now = utc_now_iso()
        if existing is None:
            agent_instance_id = new_agent_instance_id()
            cursor.execute(
                """
                INSERT INTO control_agent_instances(
                    agent_instance_id, installation_scope_id, tenant_id,
                    workspace_id, project_id, profile_key, status,
                    quota_consuming, config_revision_id, disabled_reason,
                    version, created_by, created_at, updated_by, updated_at
                ) VALUES(
                    %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, NULL, NULL,
                    1, %s, %s, %s, %s
                )
                """,
                (
                    agent_instance_id,
                    quota.installation_scope_id,
                    command.actor.tenant_id,
                    workspace.workspace_id,
                    project_id,
                    command.profile_key,
                    AgentInstanceStatus.ENABLED.value,
                    True,
                    command.actor.subject_id,
                    now,
                    command.actor.subject_id,
                    now,
                ),
            )
            self._fault("after_agent_insert")
        else:
            agent_instance_id = existing.agent_instance_id
            cursor.execute(
                """
                UPDATE control_agent_instances
                SET status = %s,
                    quota_consuming = TRUE,
                    disabled_reason = NULL,
                    version = version + 1,
                    updated_by = %s,
                    updated_at = %s
                WHERE agent_instance_id = %s
                """,
                (
                    AgentInstanceStatus.ENABLED.value,
                    command.actor.subject_id,
                    now,
                    agent_instance_id,
                ),
            )

        cursor.execute(
            """
            UPDATE control_edition_quota
            SET enabled_agent_count = enabled_agent_count + 1,
                version = version + 1,
                updated_at = %s
            WHERE quota_key = 'installation'
            """,
            (now,),
        )
        self._fault("after_counter_update")
        updated = self._agent_by_id(cursor, agent_instance_id)
        operation_id = self._insert_success_operation(
            cursor,
            quota,
            WorkspaceOperationKind.ENABLE_AGENT,
            command.idempotency_key,
            request_hash,
            command.actor.subject_id,
            command.actor.tenant_id,
            quota_snapshot,
            workspace.workspace_id,
            agent_instance_id,
            {"agent": _agent_payload(updated)},
        )
        self._fault("after_operation_insert")
        self._fault("before_outbox_insert")
        self._insert_outbox(
            cursor,
            quota.installation_scope_id,
            operation_id,
            "agent.enabled",
            "agent_instance",
            agent_instance_id,
            {
                "workspace_id": workspace.workspace_id,
                "agent_instance_id": agent_instance_id,
                "profile_key": command.profile_key,
                "changed": True,
            },
        )
        return updated

    def _disable_agent_locked(
        self,
        cursor: Any,
        command: DisableAgentCommand,
        quota: EditionQuotaRecord,
        quota_snapshot: EditionQuotaSnapshot,
        request_hash: str,
    ) -> AgentInstanceRecord:
        cursor.execute(
            """
            SELECT *
            FROM control_agent_instances
            WHERE agent_instance_id = %s
            FOR UPDATE
            """,
            (command.agent_instance_id,),
        )
        row = cursor.fetchone()
        if row is None:
            raise WorkspaceControlError(
                "AGENT_INSTANCE_NOT_FOUND",
                "Agent Instance was not found",
            )
        agent = _agent_from_row(dict(row))
        if agent.tenant_id != command.actor.tenant_id:
            raise WorkspaceControlError(
                "WORKSPACE_TENANT_MISMATCH",
                "actor tenant does not own the Agent Instance",
            )
        if agent.installation_scope_id != quota.installation_scope_id:
            raise WorkspaceControlError(
                "AGENT_PARENT_BINDING_MISMATCH",
                "Agent Instance belongs to another installation scope",
            )
        cursor.execute(
            """
            SELECT tenant_id, installation_scope_id
            FROM control_workspaces
            WHERE workspace_id = %s
            FOR UPDATE
            """,
            (agent.workspace_id,),
        )
        workspace_row = cursor.fetchone()
        if (
            workspace_row is None
            or str(workspace_row["tenant_id"]) != agent.tenant_id
            or str(workspace_row["installation_scope_id"])
            != agent.installation_scope_id
        ):
            raise WorkspaceControlError(
                "AGENT_PARENT_BINDING_MISMATCH",
                "Agent Instance parent relationship is invalid",
            )
        if command.expected_version != agent.version:
            raise WorkspaceControlError(
                "AGENT_VERSION_CONFLICT",
                "Agent Instance version does not match",
            )

        if agent.status is AgentInstanceStatus.DISABLED:
            operation_id = self._insert_success_operation(
                cursor,
                quota,
                WorkspaceOperationKind.DISABLE_AGENT,
                command.idempotency_key,
                request_hash,
                command.actor.subject_id,
                command.actor.tenant_id,
                quota_snapshot,
                agent.workspace_id,
                agent.agent_instance_id,
                {"agent": _agent_payload(agent)},
            )
            self._fault("after_operation_insert")
            self._fault("before_outbox_insert")
            self._insert_outbox(
                cursor,
                quota.installation_scope_id,
                operation_id,
                "agent.disabled",
                "agent_instance",
                agent.agent_instance_id,
                {
                    "workspace_id": agent.workspace_id,
                    "agent_instance_id": agent.agent_instance_id,
                    "profile_key": agent.profile_key,
                    "changed": False,
                },
            )
            return agent
        if not agent.quota_consuming:
            raise WorkspaceControlError(
                "AGENT_STATE_CONFLICT",
                "archived or quarantined Agent Instances cannot be disabled",
            )

        now = utc_now_iso()
        cursor.execute(
            """
            UPDATE control_agent_instances
            SET status = %s,
                quota_consuming = FALSE,
                disabled_reason = %s,
                version = version + 1,
                updated_by = %s,
                updated_at = %s
            WHERE agent_instance_id = %s
            """,
            (
                AgentInstanceStatus.DISABLED.value,
                command.disabled_reason,
                command.actor.subject_id,
                now,
                agent.agent_instance_id,
            ),
        )
        self._fault("after_agent_insert")
        cursor.execute(
            """
            SELECT COUNT(*) AS count
            FROM control_agent_instances
            WHERE quota_consuming
            """
        )
        observed_after = int(cursor.fetchone()["count"])
        cursor.execute(
            """
            UPDATE control_edition_quota
            SET enabled_agent_count = LEAST(%s, max_enabled_agent_instances),
                version = version + 1,
                updated_at = %s
            WHERE quota_key = 'installation'
            """,
            (observed_after, now),
        )
        self._fault("after_counter_update")
        updated = self._agent_by_id(cursor, agent.agent_instance_id)
        operation_id = self._insert_success_operation(
            cursor,
            quota,
            WorkspaceOperationKind.DISABLE_AGENT,
            command.idempotency_key,
            request_hash,
            command.actor.subject_id,
            command.actor.tenant_id,
            quota_snapshot,
            agent.workspace_id,
            agent.agent_instance_id,
            {"agent": _agent_payload(updated)},
        )
        self._fault("after_operation_insert")
        self._fault("before_outbox_insert")
        self._insert_outbox(
            cursor,
            quota.installation_scope_id,
            operation_id,
            "agent.disabled",
            "agent_instance",
            agent.agent_instance_id,
            {
                "workspace_id": agent.workspace_id,
                "agent_instance_id": agent.agent_instance_id,
                "profile_key": agent.profile_key,
                "changed": True,
            },
        )
        return updated

    def _lock_or_initialize_quota(
        self,
        cursor: Any,
        snapshot: EditionQuotaSnapshot,
    ) -> EditionQuotaRecord:
        now = utc_now_iso()
        cursor.execute(
            """
            INSERT INTO control_edition_quota(
                quota_key, installation_scope_id, edition,
                max_workspaces, max_enabled_agent_instances,
                max_enabled_agents_per_ws, workspace_count,
                enabled_agent_count, version, created_at, updated_at
            ) VALUES(
                'installation', %s, %s,
                %s, %s,
                %s, 0,
                0, 1, %s, %s
            )
            ON CONFLICT (quota_key) DO NOTHING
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
        quota = self._lock_quota(cursor)
        if quota is None:
            raise WorkspaceControlError(
                "WORKSPACE_QUOTA_INITIALIZATION_FAILED",
                "workspace quota authority could not be initialized",
                retryable=True,
            )
        return quota

    def _lock_quota(self, cursor: Any) -> EditionQuotaRecord | None:
        row = self._quota_row(cursor, for_update=True)
        return _quota_from_row(row) if row is not None else None

    @staticmethod
    def _quota_row(
        cursor: Any,
        *,
        for_update: bool,
        for_share: bool = False,
    ) -> Mapping[str, Any] | None:
        if for_update and for_share:
            raise ValueError("quota row cannot use FOR UPDATE and FOR SHARE")
        sql = """
            SELECT *
            FROM control_edition_quota
            WHERE quota_key = 'installation'
        """
        if for_update:
            sql += " FOR UPDATE"
        elif for_share:
            sql += " FOR SHARE"
        cursor.execute(sql)
        row = cursor.fetchone()
        return dict(row) if row is not None else None

    @staticmethod
    def _require_snapshot(
        quota: EditionQuotaRecord,
        snapshot: EditionQuotaSnapshot,
    ) -> None:
        if not quota.limits_match(snapshot):
            raise WorkspaceControlError(
                "COMMUNITY_EDITION_QUOTA_MISMATCH",
                "persisted edition limits do not match the runtime snapshot",
            )

    def _assert_structural_integrity(
        self,
        cursor: Any,
        quota: EditionQuotaRecord,
    ) -> None:
        cursor.execute(
            """
            SELECT
                COUNT(*) FILTER (WHERE quota_consuming) AS workspace_count,
                COUNT(*) FILTER (
                    WHERE quota_consuming <> (status <> 'purged')
                ) AS status_mismatch,
                COUNT(*) FILTER (
                    WHERE installation_scope_id <> %s
                ) AS installation_mismatch
            FROM control_workspaces
            """,
            (quota.installation_scope_id,),
        )
        workspace = cursor.fetchone()
        cursor.execute(
            """
            SELECT
                COUNT(*) AS agent_count,
                COUNT(*) FILTER (WHERE a.quota_consuming) AS enabled_count,
                COUNT(*) FILTER (
                    WHERE a.quota_consuming <> (
                        a.status IN (
                            'enabling',
                            'enabled',
                            'disabling',
                            'error_after_side_effect'
                        )
                    )
                ) AS status_mismatch,
                COUNT(*) FILTER (
                    WHERE w.workspace_id IS NULL
                       OR a.installation_scope_id <> %s
                       OR a.installation_scope_id
                            <> w.installation_scope_id
                       OR a.tenant_id <> w.tenant_id
                ) AS relationship_mismatch
            FROM control_agent_instances a
            LEFT JOIN control_workspaces w
              ON w.workspace_id = a.workspace_id
            """,
            (quota.installation_scope_id,),
        )
        agent = cursor.fetchone()
        cursor.execute(
            """
            SELECT COUNT(*) AS count
            FROM (
                SELECT workspace_id
                FROM control_agent_instances
                WHERE quota_consuming
                GROUP BY workspace_id
                HAVING COUNT(*) > %s
            ) AS over_limit
            """,
            (quota.max_enabled_agents_per_workspace,),
        )
        local_over_limit = int(cursor.fetchone()["count"] or 0)
        if (
            int(workspace["workspace_count"] or 0) != quota.workspace_count
            or int(agent["enabled_count"] or 0) != quota.enabled_agent_count
            or int(workspace["status_mismatch"] or 0)
            or int(workspace["installation_mismatch"] or 0)
            or int(agent["status_mismatch"] or 0)
            or int(agent["relationship_mismatch"] or 0)
            or local_over_limit
        ):
            raise WorkspaceControlError(
                "COMMUNITY_QUOTA_DRIFT",
                "workspace control counters or parent relationships have drifted",
            )

    @staticmethod
    def _assert_catalog_integrity(
        cursor: Any,
        installation_scope_id: str,
        catalog: AgentCatalogPolicy,
    ) -> None:
        cursor.execute(
            """
            SELECT profile_key, project_id
            FROM control_agent_instances
            WHERE installation_scope_id = %s
            """,
            (installation_scope_id,),
        )
        trusted = catalog.as_dict()
        for row in cursor.fetchall():
            if trusted.get(str(row["profile_key"])) != str(row["project_id"]):
                raise WorkspaceControlError(
                    "AGENT_CATALOG_BINDING_MISMATCH",
                    "persisted Agent binding is not in the trusted Catalog",
                )

    @staticmethod
    def _operation_row(
        cursor: Any,
        installation_scope_id: str,
        kind: WorkspaceOperationKind,
        idempotency_key: str,
    ) -> Mapping[str, Any] | None:
        cursor.execute(
            """
            SELECT *
            FROM control_workspace_operations
            WHERE installation_scope_id = %s
              AND operation_kind = %s
              AND idempotency_key = %s
            FOR UPDATE
            """,
            (
                installation_scope_id,
                kind.value,
                idempotency_key,
            ),
        )
        row = cursor.fetchone()
        return dict(row) if row is not None else None

    def _replay_bootstrap(
        self,
        cursor: Any,
        operation: Mapping[str, Any],
        request_hash: str,
    ) -> tuple[
        WorkspaceBootstrapResult | None,
        WorkspaceControlError | None,
    ]:
        error = self._replay_error(operation, request_hash)
        if error is not None:
            return None, error
        result_json = _json_mapping(operation.get("result_json"))
        workspace_payload = _json_mapping(result_json.get("workspace"))
        agent_payloads = result_json.get("agent_instances")
        if not workspace_payload or not isinstance(agent_payloads, list):
            raise WorkspaceControlError(
                "WORKSPACE_OPERATION_RESULT_MISSING",
                "bootstrap replay is missing its Workspace result",
            )
        return (
            WorkspaceBootstrapResult(
                workspace=_workspace_from_row(workspace_payload),
                agent_instances=tuple(
                    _agent_from_row(_json_mapping(payload))
                    for payload in agent_payloads
                ),
                replayed=True,
            ),
            None,
        )

    def _replay_workspace(
        self,
        cursor: Any,
        operation: Mapping[str, Any],
        request_hash: str,
    ) -> tuple[WorkspaceRecord | None, WorkspaceControlError | None]:
        error = self._replay_error(operation, request_hash)
        if error is not None:
            return None, error
        result_json = _json_mapping(operation.get("result_json"))
        workspace_payload = _json_mapping(result_json.get("workspace"))
        if not workspace_payload:
            raise WorkspaceControlError(
                "WORKSPACE_OPERATION_RESULT_MISSING",
                "Workspace replay is missing its result",
            )
        return _workspace_from_row(workspace_payload), None

    def _replay_agent(
        self,
        cursor: Any,
        operation: Mapping[str, Any],
        request_hash: str,
    ) -> tuple[AgentInstanceRecord | None, WorkspaceControlError | None]:
        error = self._replay_error(operation, request_hash)
        if error is not None:
            return None, error
        result_json = _json_mapping(operation.get("result_json"))
        agent_payload = _json_mapping(result_json.get("agent"))
        if not agent_payload:
            raise WorkspaceControlError(
                "WORKSPACE_OPERATION_RESULT_MISSING",
                "Agent replay is missing its result",
            )
        return _agent_from_row(agent_payload), None

    @staticmethod
    def _replay_error(
        operation: Mapping[str, Any],
        request_hash: str,
    ) -> WorkspaceControlError | None:
        if str(operation["request_hash"]) != request_hash:
            return WorkspaceControlError(
                "IDEMPOTENCY_KEY_REUSED",
                "idempotency_key was already used for a different request",
            )
        if str(operation["status"]) == OperationStatus.REJECTED.value:
            result_json = _json_mapping(operation.get("result_json"))
            return WorkspaceControlError(
                str(operation.get("error_code") or "WORKSPACE_OPERATION_REJECTED"),
                str(
                    result_json.get("message")
                    or "the prior Workspace operation was rejected"
                ),
                retryable=bool(result_json.get("retryable", False)),
            )
        return None

    def _insert_success_operation(
        self,
        cursor: Any,
        quota: EditionQuotaRecord,
        kind: WorkspaceOperationKind,
        idempotency_key: str,
        request_hash: str,
        actor_subject_id: str,
        tenant_id: str,
        snapshot: EditionQuotaSnapshot,
        workspace_id: str | None,
        agent_instance_id: str | None,
        result_json: Mapping[str, Any],
    ) -> str:
        operation_id = new_operation_id()
        now = utc_now_iso()
        cursor.execute(
            """
            INSERT INTO control_workspace_operations(
                operation_id, installation_scope_id, operation_kind,
                idempotency_key, request_hash, actor_subject_id, tenant_id,
                workspace_id, agent_instance_id, edition,
                edition_limits_json, status, result_json, error_code,
                created_at, updated_at
            ) VALUES(
                %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s,
                %s, %s, %s, NULL,
                %s, %s
            )
            """,
            (
                operation_id,
                quota.installation_scope_id,
                kind.value,
                idempotency_key,
                request_hash,
                actor_subject_id,
                tenant_id,
                workspace_id,
                agent_instance_id,
                snapshot.edition,
                psycopg2.extras.Json(snapshot.as_dict()),
                OperationStatus.SUCCEEDED.value,
                psycopg2.extras.Json(dict(result_json)),
                now,
                now,
            ),
        )
        return operation_id

    def _insert_rejected_operation(
        self,
        cursor: Any,
        quota: EditionQuotaRecord,
        kind: WorkspaceOperationKind,
        idempotency_key: str,
        request_hash: str,
        actor_subject_id: str,
        tenant_id: str,
        snapshot: EditionQuotaSnapshot,
        error: WorkspaceControlError,
    ) -> None:
        if error.code == "IDEMPOTENCY_KEY_REUSED":
            return
        operation_id = new_operation_id()
        now = utc_now_iso()
        cursor.execute(
            """
            INSERT INTO control_workspace_operations(
                operation_id, installation_scope_id, operation_kind,
                idempotency_key, request_hash, actor_subject_id, tenant_id,
                workspace_id, agent_instance_id, edition,
                edition_limits_json, status, result_json, error_code,
                created_at, updated_at
            ) VALUES(
                %s, %s, %s,
                %s, %s, %s, %s,
                NULL, NULL, %s,
                %s, %s, %s, %s,
                %s, %s
            )
            """,
            (
                operation_id,
                quota.installation_scope_id,
                kind.value,
                idempotency_key,
                request_hash,
                actor_subject_id,
                tenant_id,
                snapshot.edition,
                psycopg2.extras.Json(snapshot.as_dict()),
                OperationStatus.REJECTED.value,
                psycopg2.extras.Json(
                    {
                        "message": error.message,
                        "retryable": error.retryable,
                    }
                ),
                error.code,
                now,
                now,
            ),
        )

    @staticmethod
    def _insert_outbox(
        cursor: Any,
        installation_scope_id: str,
        operation_id: str,
        event_type: str,
        aggregate_type: str,
        aggregate_id: str,
        payload: Mapping[str, Any],
    ) -> None:
        cursor.execute(
            """
            INSERT INTO control_outbox(
                outbox_id, installation_scope_id, operation_id,
                event_type, aggregate_type, aggregate_id, payload_json,
                created_at, published_at, attempt_count, last_error_code
            ) VALUES(
                %s, %s, %s,
                %s, %s, %s, %s,
                %s, NULL, 0, NULL
            )
            """,
            (
                new_outbox_id(),
                installation_scope_id,
                operation_id,
                event_type,
                aggregate_type,
                aggregate_id,
                psycopg2.extras.Json(dict(payload)),
                utc_now_iso(),
            ),
        )

    @staticmethod
    def _workspace_by_id(cursor: Any, workspace_id: str) -> WorkspaceRecord:
        cursor.execute(
            """
            SELECT *
            FROM control_workspaces
            WHERE workspace_id = %s
            """,
            (workspace_id,),
        )
        row = cursor.fetchone()
        if row is None:
            raise WorkspaceControlError(
                "WORKSPACE_OPERATION_RESULT_MISSING",
                "Workspace operation result no longer exists",
            )
        return _workspace_from_row(dict(row))

    @staticmethod
    def _agent_by_id(cursor: Any, agent_instance_id: str) -> AgentInstanceRecord:
        cursor.execute(
            """
            SELECT *
            FROM control_agent_instances
            WHERE agent_instance_id = %s
            """,
            (agent_instance_id,),
        )
        row = cursor.fetchone()
        if row is None:
            raise WorkspaceControlError(
                "WORKSPACE_OPERATION_RESULT_MISSING",
                "Agent operation result no longer exists",
            )
        return _agent_from_row(dict(row))

    @staticmethod
    def _agents_by_ids(
        cursor: Any,
        agent_instance_ids: list[str],
    ) -> tuple[AgentInstanceRecord, ...]:
        if not agent_instance_ids:
            return ()
        cursor.execute(
            """
            SELECT *
            FROM control_agent_instances
            WHERE agent_instance_id = ANY(%s)
            ORDER BY profile_key, agent_instance_id
            """,
            (agent_instance_ids,),
        )
        rows = tuple(_agent_from_row(dict(row)) for row in cursor.fetchall())
        if len(rows) != len(agent_instance_ids):
            raise WorkspaceControlError(
                "WORKSPACE_OPERATION_RESULT_MISSING",
                "one or more Agent operation results no longer exist",
            )
        return rows

    def _integrity_report_locked(
        self,
        cursor: Any,
        quota: EditionQuotaRecord,
        snapshot: EditionQuotaSnapshot | None,
        catalog: AgentCatalogPolicy | None,
    ) -> WorkspaceIntegrityReport:
        errors: list[str] = []
        cursor.execute(
            """
            SELECT
                COUNT(*) FILTER (WHERE quota_consuming) AS workspace_count,
                COUNT(*) FILTER (
                    WHERE quota_consuming <> (status <> 'purged')
                ) AS status_mismatch,
                COUNT(*) FILTER (
                    WHERE installation_scope_id <> %s
                ) AS installation_mismatch,
                COUNT(*) FILTER (
                    WHERE is_default AND status <> 'purged'
                ) AS default_count
            FROM control_workspaces
            """,
            (quota.installation_scope_id,),
        )
        workspace = cursor.fetchone()
        cursor.execute(
            """
            SELECT
                COUNT(*) AS agent_count,
                COUNT(*) FILTER (WHERE a.quota_consuming) AS enabled_count,
                COUNT(*) FILTER (
                    WHERE a.quota_consuming <> (
                        a.status IN (
                            'enabling',
                            'enabled',
                            'disabling',
                            'error_after_side_effect'
                        )
                    )
                ) AS status_mismatch,
                COUNT(*) FILTER (
                    WHERE w.workspace_id IS NULL
                       OR a.installation_scope_id <> %s
                       OR a.installation_scope_id
                            <> w.installation_scope_id
                       OR a.tenant_id <> w.tenant_id
                ) AS relationship_mismatch
            FROM control_agent_instances a
            LEFT JOIN control_workspaces w
              ON w.workspace_id = a.workspace_id
            """,
            (quota.installation_scope_id,),
        )
        agent = cursor.fetchone()
        workspace_count = int(workspace["workspace_count"] or 0)
        agent_instance_count = int(agent["agent_count"] or 0)
        enabled_count = int(agent["enabled_count"] or 0)
        if (
            workspace_count != quota.workspace_count
            or enabled_count != quota.enabled_agent_count
        ):
            errors.append("COMMUNITY_QUOTA_DRIFT")
        if int(workspace["status_mismatch"] or 0) or int(
            workspace["installation_mismatch"] or 0
        ):
            errors.append("WORKSPACE_STATUS_OR_SCOPE_DRIFT")
        if int(agent["status_mismatch"] or 0) or int(
            agent["relationship_mismatch"] or 0
        ):
            errors.append("AGENT_PARENT_OR_STATUS_DRIFT")
        if snapshot is not None and not quota.limits_match(snapshot):
            errors.append("COMMUNITY_EDITION_QUOTA_MISMATCH")
        if (
            workspace_count > quota.max_workspaces
            or enabled_count > quota.max_enabled_agent_instances
        ):
            errors.append("COMMUNITY_QUOTA_LIMIT_EXCEEDED")
        cursor.execute(
            """
            SELECT COUNT(*) AS count
            FROM (
                SELECT workspace_id
                FROM control_agent_instances
                WHERE quota_consuming
                GROUP BY workspace_id
                HAVING COUNT(*) > %s
            ) AS over_limit
            """,
            (quota.max_enabled_agents_per_workspace,),
        )
        if int(cursor.fetchone()["count"] or 0):
            errors.append("COMMUNITY_WORKSPACE_AGENT_LIMIT_EXCEEDED")
        catalog_complete = False
        if catalog is not None:
            cursor.execute(
                """
                SELECT profile_key, project_id, status
                FROM control_agent_instances
                WHERE installation_scope_id = %s
                """,
                (quota.installation_scope_id,),
            )
            trusted = catalog.as_dict()
            rows = cursor.fetchall()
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
                errors.append("AGENT_CATALOG_BINDING_MISMATCH")
        unique_errors = tuple(dict.fromkeys(errors))
        quota_error_codes = {
            "COMMUNITY_QUOTA_DRIFT",
            "COMMUNITY_EDITION_QUOTA_MISMATCH",
            "COMMUNITY_QUOTA_LIMIT_EXCEEDED",
            "COMMUNITY_WORKSPACE_AGENT_LIMIT_EXCEEDED",
        }
        relationship_error_codes = {
            "WORKSPACE_STATUS_OR_SCOPE_DRIFT",
            "AGENT_PARENT_OR_STATUS_DRIFT",
            "AGENT_CATALOG_BINDING_MISMATCH",
        }
        quota_ok = not any(code in quota_error_codes for code in unique_errors)
        relationships_ok = not any(
            code in relationship_error_codes for code in unique_errors
        )
        return WorkspaceIntegrityReport(
            initialized=True,
            schema_ok=True,
            quota_ok=quota_ok,
            relationships_ok=relationships_ok,
            default_workspace_present=int(workspace["default_count"] or 0) > 0,
            increase_operations_allowed=quota_ok and relationships_ok,
            error_codes=unique_errors,
            observed_workspace_count=workspace_count,
            observed_enabled_agent_count=enabled_count,
            observed_agent_instance_count=agent_instance_count,
            catalog_complete=catalog_complete,
        )

    def _schema_errors(self) -> list[str]:
        try:
            with self.pool.connection() as connection:
                original_autocommit = connection.autocommit
                connection.autocommit = True
                try:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            """
                            SELECT name, to_regclass(name) AS relation
                            FROM unnest(%s::text[]) AS names(name)
                            """,
                            (list(_REQUIRED_TABLES),),
                        )
                        missing = [
                            str(row["name"])
                            for row in cursor.fetchall()
                            if row["relation"] is None
                        ]
                        if missing:
                            return ["CONTROL_SCHEMA_INVALID"]
                        if not self._schema_shape_valid(cursor):
                            return ["CONTROL_SCHEMA_INVALID"]
                        cursor.execute(
                            """
                            SELECT version, name, checksum
                            FROM control_schema_migrations
                            ORDER BY version
                            """
                        )
                        applied = {
                            int(row["version"]): (
                                str(row["name"]),
                                str(row["checksum"]),
                            )
                            for row in cursor.fetchall()
                        }
                finally:
                    connection.autocommit = original_autocommit
        except psycopg2.Error:
            return ["CONTROL_SCHEMA_UNAVAILABLE"]
        expected = {
            migration.version: (migration.name, migration.checksum)
            for migration in WORKSPACE_CONTROL_MIGRATIONS
        }
        if applied != expected:
            return ["CONTROL_SCHEMA_CHECKSUM_MISMATCH"]
        return []

    @staticmethod
    def _schema_shape_valid(cursor: Any) -> bool:
        expected_constraint_counts = {
            "control_edition_quota": {"p": 1, "u": 1, "c": 7},
            "control_workspaces": {"p": 1, "u": 2, "f": 1, "c": 3},
            "control_agent_instances": {
                "p": 1,
                "u": 3,
                "f": 1,
                "c": 3,
            },
            "control_workspace_operations": {
                "p": 1,
                "u": 2,
                "f": 3,
                "c": 1,
            },
            "control_outbox": {"p": 1, "u": 1, "f": 1, "c": 1},
        }
        cursor.execute(
            """
            SELECT c.relname AS table_name,
                   x.contype,
                   COUNT(*) AS count
            FROM pg_constraint x
            JOIN pg_class c ON c.oid = x.conrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = current_schema()
              AND c.relname = ANY(%s)
            GROUP BY c.relname, x.contype
            """,
            (list(expected_constraint_counts),),
        )
        observed: dict[str, dict[str, int]] = {}
        for row in cursor.fetchall():
            observed.setdefault(str(row["table_name"]), {})[str(row["contype"])] = int(
                row["count"]
            )
        for table_name, expected in expected_constraint_counts.items():
            table_counts = observed.get(table_name, {})
            if any(
                table_counts.get(kind, 0) < minimum
                for kind, minimum in expected.items()
            ):
                return False

        required_indexes = {
            "uq_control_workspace_live_slug": (
                "control_workspaces",
                "where",
                "purged",
            ),
            "uq_control_workspace_live_default": (
                "control_workspaces",
                "where",
                "purged",
            ),
            "ix_control_workspace_installation": (
                "control_workspaces",
                "installation_scope_id",
                "status",
            ),
            "ix_control_agent_workspace_status": (
                "control_agent_instances",
                "workspace_id",
                "status",
            ),
            "ix_control_agent_installation_status": (
                "control_agent_instances",
                "installation_scope_id",
                "status",
            ),
            "ix_control_operation_created": (
                "control_workspace_operations",
                "created_at",
                "operation_id",
            ),
            "ix_control_outbox_unpublished": (
                "control_outbox",
                "published_at",
                "created_at",
            ),
        }
        cursor.execute(
            """
            SELECT indexname, tablename, indexdef
            FROM pg_indexes
            WHERE schemaname = current_schema()
              AND indexname = ANY(%s)
            """,
            (list(required_indexes),),
        )
        indexes = {
            str(row["indexname"]): (
                str(row["tablename"]),
                str(row["indexdef"]).lower(),
            )
            for row in cursor.fetchall()
        }
        for name, fragments in required_indexes.items():
            index = indexes.get(name)
            if index is None or index[0] != fragments[0]:
                return False
            if any(fragment not in index[1] for fragment in fragments[1:]):
                return False

        cursor.execute(
            """
            SELECT c.relname AS table_name,
                   x.contype,
                   pg_get_constraintdef(x.oid) AS definition
            FROM pg_constraint x
            JOIN pg_class c ON c.oid = x.conrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = current_schema()
              AND c.relname IN (
                  'control_agent_instances',
                  'control_workspace_operations',
                  'control_outbox'
              )
            """
        )
        definitions: dict[str, list[str]] = {}
        for row in cursor.fetchall():
            normalized = "".join(
                str(row["definition"]).lower().replace('"', "").split()
            )
            definitions.setdefault(str(row["table_name"]), []).append(normalized)
        required_definition_fragments = {
            "control_agent_instances": (
                "foreignkey(workspace_id,installation_scope_id,tenant_id)",
                "control_workspaces(workspace_id,installation_scope_id,tenant_id)",
            ),
            "control_workspace_operations": (
                "unique(installation_scope_id,operation_kind,idempotency_key)",
                "foreignkey(workspace_id,installation_scope_id)",
                "control_workspaces(workspace_id,installation_scope_id)",
                "foreignkey(agent_instance_id,workspace_id,installation_scope_id)",
                "control_agent_instances"
                "(agent_instance_id,workspace_id,installation_scope_id)",
            ),
            "control_outbox": (
                "foreignkey(operation_id,installation_scope_id)",
                "control_workspace_operations(operation_id,installation_scope_id)",
            ),
        }
        for table_name, fragments in required_definition_fragments.items():
            combined = "\n".join(definitions.get(table_name, ()))
            if any(fragment not in combined for fragment in fragments):
                return False
        return True

    def _fetch_one(
        self,
        sql: str,
        parameters: tuple[Any, ...] = (),
    ) -> Mapping[str, Any] | None:
        try:
            with self.pool.connection() as connection:
                original_autocommit = connection.autocommit
                connection.autocommit = True
                try:
                    with connection.cursor() as cursor:
                        cursor.execute(sql, parameters)
                        row = cursor.fetchone()
                finally:
                    connection.autocommit = original_autocommit
        except psycopg2.Error:
            raise self._storage_error() from None
        return dict(row) if row is not None else None

    def _fetch_all(
        self,
        sql: str,
        parameters: tuple[Any, ...] = (),
    ) -> tuple[Mapping[str, Any], ...]:
        try:
            with self.pool.connection() as connection:
                original_autocommit = connection.autocommit
                connection.autocommit = True
                try:
                    with connection.cursor() as cursor:
                        cursor.execute(sql, parameters)
                        rows = cursor.fetchall()
                finally:
                    connection.autocommit = original_autocommit
        except psycopg2.Error:
            raise self._storage_error() from None
        return tuple(dict(row) for row in rows)

    @staticmethod
    def _constraint_error(
        error: psycopg2.IntegrityError,
    ) -> WorkspaceControlError:
        del error
        return WorkspaceControlError(
            "WORKSPACE_CONTROL_CONSTRAINT_VIOLATION",
            "workspace control data violated an authoritative constraint",
        )

    @staticmethod
    def _storage_error() -> WorkspaceControlError:
        return WorkspaceControlError(
            "WORKSPACE_CONTROL_STORAGE_UNAVAILABLE",
            "workspace control storage is unavailable",
            retryable=True,
        )


PgWorkspaceControlRepository = PostgresWorkspaceControlRepository
