"""Trusted domain service for Workspace Control mutations."""

from __future__ import annotations

from app.persistence.workspace_repository import WorkspaceControlRepository
from app.workspaces.contracts import (
    COMMUNITY_PROFILE_KEYS,
    ActorContext,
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
    WorkspaceControlError,
    WorkspaceIntegrityReport,
    WorkspaceRecord,
)


_COMMUNITY_MAX_WORKSPACES = 1
_COMMUNITY_MAX_ENABLED_AGENTS = 3


class WorkspaceControlService:
    """Validate trusted inputs and delegate each mutation to one DB transaction.

    Mutation methods intentionally do not pre-read current aggregate state.
    Repositories must arbitrate an existing idempotency operation first, then
    lock and recheck tenant, parent, status, and expected-version constraints.
    This preserves replay after a later operation changed the current state.
    """

    def __init__(
        self,
        repository: WorkspaceControlRepository,
        quota_snapshot: EditionQuotaSnapshot,
        catalog: AgentCatalogPolicy,
    ) -> None:
        self._validate_community_snapshot(quota_snapshot, catalog)
        self.repository = repository
        self.quota_snapshot = quota_snapshot
        self.catalog = catalog

    @staticmethod
    def _validate_community_snapshot(
        quota_snapshot: EditionQuotaSnapshot,
        catalog: AgentCatalogPolicy,
    ) -> None:
        if quota_snapshot.edition != "community":
            raise WorkspaceControlError(
                "COMMUNITY_EDITION_SNAPSHOT_REQUIRED",
                "Workspace Control requires the immutable community edition snapshot",
            )
        expected_limits = (
            _COMMUNITY_MAX_WORKSPACES,
            _COMMUNITY_MAX_ENABLED_AGENTS,
            _COMMUNITY_MAX_ENABLED_AGENTS,
        )
        actual_limits = (
            quota_snapshot.max_workspaces,
            quota_snapshot.max_enabled_agent_instances,
            quota_snapshot.max_enabled_agents_per_workspace,
        )
        if actual_limits != expected_limits:
            raise WorkspaceControlError(
                "COMMUNITY_EDITION_LIMITS_INVALID",
                "community Workspace Control limits must remain fixed at 1 Workspace and 3 enabled Agents",
            )
        if len(catalog.entries) != len(COMMUNITY_PROFILE_KEYS) or set(
            catalog.allowed_profile_keys
        ) != set(COMMUNITY_PROFILE_KEYS):
            raise WorkspaceControlError(
                "COMMUNITY_AGENT_CATALOG_INVALID",
                "community Agent catalog must contain exactly crm, erp, and mall",
            )

    def bootstrap_default(
        self,
        *,
        actor: ActorContext,
        idempotency_key: str,
    ) -> WorkspaceBootstrapResult:
        command = WorkspaceBootstrapCommand(
            actor=actor,
            idempotency_key=idempotency_key,
        )
        return self.repository.bootstrap_default(
            command,
            self.quota_snapshot,
            self.catalog,
        )

    def create_workspace(
        self,
        *,
        actor: ActorContext,
        idempotency_key: str,
        slug: str,
        name: str,
        is_default: bool = False,
    ) -> WorkspaceRecord:
        command = CreateWorkspaceCommand(
            actor=actor,
            idempotency_key=idempotency_key,
            slug=slug,
            name=name,
            is_default=is_default,
        )
        return self.repository.create_workspace(command, self.quota_snapshot)

    def enable_agent(
        self,
        *,
        actor: ActorContext,
        idempotency_key: str,
        workspace_id: str,
        profile_key: str,
        expected_version: int | None = None,
    ) -> AgentInstanceRecord:
        command = EnableAgentCommand(
            actor=actor,
            idempotency_key=idempotency_key,
            workspace_id=workspace_id,
            profile_key=profile_key,
            expected_version=expected_version,
        )
        self.catalog.resolve(command.profile_key)

        return self.repository.enable_agent(
            command,
            self.quota_snapshot,
            self.catalog,
        )

    def update_workspace(
        self,
        *,
        actor: ActorContext,
        idempotency_key: str,
        workspace_id: str,
        name: str,
        expected_version: int,
    ) -> WorkspaceRecord:
        command = UpdateWorkspaceCommand(
            actor=actor,
            idempotency_key=idempotency_key,
            workspace_id=workspace_id,
            name=name,
            expected_version=expected_version,
        )
        return self.repository.update_workspace(command, self.quota_snapshot)

    def disable_agent(
        self,
        *,
        actor: ActorContext,
        idempotency_key: str,
        agent_instance_id: str,
        expected_version: int,
        disabled_reason: str | None = None,
    ) -> AgentInstanceRecord:
        command = DisableAgentCommand(
            actor=actor,
            idempotency_key=idempotency_key,
            agent_instance_id=agent_instance_id,
            expected_version=expected_version,
            disabled_reason=disabled_reason,
        )
        return self.repository.disable_agent(command, self.quota_snapshot)

    def get_quota(self) -> EditionQuotaRecord | None:
        return self.repository.get_quota()

    def get_default_workspace(
        self,
        *,
        actor: ActorContext,
    ) -> WorkspaceRecord | None:
        workspace = self.repository.get_default_workspace(actor.tenant_id)
        if workspace is None:
            return None
        if workspace.tenant_id != actor.tenant_id:
            raise WorkspaceControlError(
                "WORKSPACE_TENANT_SCOPE_VIOLATION",
                "repository returned a default Workspace outside the trusted actor tenant",
            )
        return workspace

    def get_workspace(
        self,
        *,
        actor: ActorContext,
        workspace_id: str,
    ) -> WorkspaceRecord:
        return self._require_workspace_for_actor(actor, workspace_id)

    def list_workspaces(
        self,
        *,
        actor: ActorContext,
    ) -> tuple[WorkspaceRecord, ...]:
        records = self.repository.list_workspaces(tenant_id=actor.tenant_id)
        if any(item.tenant_id != actor.tenant_id for item in records):
            raise WorkspaceControlError(
                "WORKSPACE_TENANT_SCOPE_VIOLATION",
                "repository returned a Workspace outside the trusted actor tenant",
            )
        return records

    def list_agent_instances(
        self,
        *,
        actor: ActorContext,
        workspace_id: str,
    ) -> tuple[AgentInstanceRecord, ...]:
        workspace = self._require_workspace_for_actor(actor, workspace_id)
        records = self.repository.list_agent_instances(workspace.workspace_id)
        for record in records:
            self._validate_agent_parent(record, workspace)
        return records

    def integrity_report(self) -> WorkspaceIntegrityReport:
        return self.repository.integrity_report(
            self.quota_snapshot,
            self.catalog,
        )

    def _require_workspace_for_actor(
        self,
        actor: ActorContext,
        workspace_id: str,
    ) -> WorkspaceRecord:
        workspace = self.repository.get_workspace(workspace_id)
        if workspace is None:
            raise WorkspaceControlError(
                "WORKSPACE_NOT_FOUND",
                "Workspace was not found",
            )
        if workspace.tenant_id != actor.tenant_id:
            raise WorkspaceControlError(
                "WORKSPACE_TENANT_MISMATCH",
                "the trusted actor tenant does not own this Workspace",
            )
        return workspace

    @staticmethod
    def _validate_agent_parent(
        agent: AgentInstanceRecord,
        workspace: WorkspaceRecord,
    ) -> None:
        if (
            agent.workspace_id != workspace.workspace_id
            or agent.tenant_id != workspace.tenant_id
            or agent.installation_scope_id != workspace.installation_scope_id
        ):
            raise WorkspaceControlError(
                "AGENT_PARENT_BINDING_MISMATCH",
                "Agent Instance parent binding is inconsistent",
            )
