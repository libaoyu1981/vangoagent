"""Persistent Workspace and Agent Instance control-plane domain."""

from typing import TYPE_CHECKING, Any

from .contracts import (
    COMMUNITY_PROFILE_KEYS,
    ActorContext,
    AgentCatalogEntry,
    AgentCatalogPolicy,
    AgentInstanceRecord,
    AgentInstanceStatus,
    ControlOutboxRecord,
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
    WorkspaceOperationRecord,
    WorkspaceRecord,
    WorkspaceStatus,
    agent_status_consumes_quota,
    canonical_json,
    canonical_request_hash,
    new_agent_instance_id,
    new_installation_scope_id,
    new_operation_id,
    new_outbox_id,
    new_workspace_id,
    utc_now_iso,
    validate_idempotency_key,
    workspace_status_consumes_quota,
)
from .state_scope import WorkspaceDescriptorScope, WorkspaceStateAuthority

if TYPE_CHECKING:
    from .service import WorkspaceControlService

__all__ = [
    "COMMUNITY_PROFILE_KEYS",
    "ActorContext",
    "AgentCatalogEntry",
    "AgentCatalogPolicy",
    "AgentInstanceRecord",
    "AgentInstanceStatus",
    "ControlOutboxRecord",
    "CreateWorkspaceCommand",
    "DisableAgentCommand",
    "EditionQuotaRecord",
    "EditionQuotaSnapshot",
    "EnableAgentCommand",
    "OperationStatus",
    "UpdateWorkspaceCommand",
    "WorkspaceBootstrapCommand",
    "WorkspaceBootstrapResult",
    "WorkspaceControlError",
    "WorkspaceControlService",
    "WorkspaceDescriptorScope",
    "WorkspaceIntegrityReport",
    "WorkspaceOperationKind",
    "WorkspaceOperationRecord",
    "WorkspaceRecord",
    "WorkspaceStateAuthority",
    "WorkspaceStatus",
    "agent_status_consumes_quota",
    "canonical_json",
    "canonical_request_hash",
    "new_agent_instance_id",
    "new_installation_scope_id",
    "new_operation_id",
    "new_outbox_id",
    "new_workspace_id",
    "utc_now_iso",
    "validate_idempotency_key",
    "workspace_status_consumes_quota",
]


def __getattr__(name: str) -> Any:
    if name == "WorkspaceControlService":
        from .service import WorkspaceControlService

        return WorkspaceControlService
    raise AttributeError(name)
