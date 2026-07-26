"""P13 Agent and immutable Revision registry contract proof."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from app.control_registry import canonical_checksum


class AgentRegistryError(RuntimeError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class AgentRecord:
    agent_id: str
    tenant_id: str
    project_id: str
    owner_subject_id: str
    profile_key: str
    status: str = "import_preview"

    def __post_init__(self) -> None:
        if not self.agent_id or not self.project_id:
            raise AgentRegistryError("AGENT_IDENTITY_REQUIRED", "agent_id and project_id are required")


@dataclass(frozen=True, slots=True)
class RevisionRecord:
    revision_id: str
    agent_id: str
    tenant_id: str
    project_id: str
    profile_key: str
    config_checksum: str
    provenance: Mapping[str, Any]
    immutable: bool = True
    bootstrap_revision: bool = True

    def __post_init__(self) -> None:
        if not self.immutable:
            raise AgentRegistryError("REVISION_IMMUTABLE_REQUIRED", "Revision must be immutable")
        if not self.revision_id or not self.agent_id:
            raise AgentRegistryError("REVISION_IDENTITY_REQUIRED", "revision_id and agent_id are required")

    def public(self) -> dict[str, Any]:
        return {
            "revision_id": self.revision_id,
            "agent_id": self.agent_id,
            "tenant_id": self.tenant_id,
            "project_id": self.project_id,
            "profile_key": self.profile_key,
            "config_checksum": self.config_checksum,
            "provenance": dict(self.provenance),
            "immutable": self.immutable,
            "bootstrap_revision": self.bootstrap_revision,
        }


def bootstrap_revision(
    *,
    profile_key: str,
    agent_id: str,
    revision_id: str,
    tenant_id: str,
    project_id: str,
    config_payload: Mapping[str, Any],
    created_by_operation: str,
    audit_ref: str,
) -> RevisionRecord:
    if not agent_id or not revision_id:
        raise AgentRegistryError("APPROVED_PROFILE_MAPPING_REQUIRED", "profile_key must use audited profile_key→agent_id mapping")
    return RevisionRecord(
        revision_id=revision_id,
        agent_id=agent_id,
        tenant_id=tenant_id,
        project_id=project_id,
        profile_key=profile_key,
        config_checksum=canonical_checksum(config_payload),
        provenance={
            "source": "legacy_profile_config",
            "created_by_operation": created_by_operation,
            "audit_ref": audit_ref,
        },
    )


class InMemoryAgentRegistry:
    def __init__(self) -> None:
        self._agents: dict[str, AgentRecord] = {}
        self._revisions: dict[str, RevisionRecord] = {}

    def add_agent(self, record: AgentRecord) -> AgentRecord:
        if record.agent_id in self._agents:
            raise AgentRegistryError("DUPLICATE_AGENT_ID", "duplicate agent_id")
        self._agents[record.agent_id] = record
        return record

    def add_revision(self, record: RevisionRecord) -> RevisionRecord:
        if record.revision_id in self._revisions:
            raise AgentRegistryError("DUPLICATE_REVISION_ID", "duplicate revision_id")
        if record.agent_id not in self._agents:
            raise AgentRegistryError("UNKNOWN_AGENT", "revision references unknown agent")
        self._revisions[record.revision_id] = record
        return record
