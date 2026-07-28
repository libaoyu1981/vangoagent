"""Single-authority persistence contract for Workspace Control."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from app.workspaces.contracts import (
    AgentCatalogPolicy,
    AgentInstanceRecord,
    CreateWorkspaceCommand,
    DisableAgentCommand,
    EditionQuotaRecord,
    EditionQuotaSnapshot,
    EnableAgentCommand,
    UpdateWorkspaceCommand,
    WorkspaceBootstrapCommand,
    WorkspaceBootstrapResult,
    WorkspaceIntegrityReport,
    WorkspaceRecord,
)


@runtime_checkable
class WorkspaceControlRepository(Protocol):
    """Atomic repository boundary shared by SQLite and PostgreSQL.

    High-level mutation methods each own exactly one database transaction.
    Implementations must arbitrate idempotency, authoritative counts, versions,
    parent relationships, operation evidence, and outbox evidence inside that
    transaction.  ``ensure_schema`` creates schema only; the quota singleton is
    initialized by the first increase-type mutation under its database lock.
    """

    def ensure_schema(self) -> None: ...

    def bootstrap_default(
        self,
        command: WorkspaceBootstrapCommand,
        quota_snapshot: EditionQuotaSnapshot,
        catalog: AgentCatalogPolicy,
    ) -> WorkspaceBootstrapResult: ...

    def create_workspace(
        self,
        command: CreateWorkspaceCommand,
        quota_snapshot: EditionQuotaSnapshot,
    ) -> WorkspaceRecord: ...

    def enable_agent(
        self,
        command: EnableAgentCommand,
        quota_snapshot: EditionQuotaSnapshot,
        catalog: AgentCatalogPolicy,
    ) -> AgentInstanceRecord: ...

    def update_workspace(
        self,
        command: UpdateWorkspaceCommand,
        quota_snapshot: EditionQuotaSnapshot,
    ) -> WorkspaceRecord: ...

    def disable_agent(
        self,
        command: DisableAgentCommand,
        quota_snapshot: EditionQuotaSnapshot,
    ) -> AgentInstanceRecord: ...

    def get_quota(self) -> EditionQuotaRecord | None: ...

    def get_workspace(self, workspace_id: str) -> WorkspaceRecord | None: ...

    def get_default_workspace(self, tenant_id: str) -> WorkspaceRecord | None: ...

    def list_workspaces(
        self,
        *,
        tenant_id: str | None = None,
    ) -> tuple[WorkspaceRecord, ...]: ...

    def get_agent_instance(
        self,
        agent_instance_id: str,
    ) -> AgentInstanceRecord | None: ...

    def list_agent_instances(
        self,
        workspace_id: str,
    ) -> tuple[AgentInstanceRecord, ...]: ...

    def integrity_report(
        self,
        quota_snapshot: EditionQuotaSnapshot | None = None,
        catalog: AgentCatalogPolicy | None = None,
    ) -> WorkspaceIntegrityReport: ...
