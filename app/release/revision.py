"""P25 immutable Revision contract proof."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Mapping

from app.gateway.resource_scope import ResourceScope


P25_RELEASE_CONTRACT_VERSION = "cpv2-p25-r0-release-traffic-v1"


@dataclass(frozen=True)
class RevisionComponentRefs:
    prompt_version: str
    model_version: str
    tool_versions: Mapping[str, str]
    mcp_versions: Mapping[str, str]
    skill_versions: Mapping[str, str]
    knowledge_snapshot: str
    memory_namespace: str
    policy_version: str

    def public(self) -> dict[str, Any]:
        return {
            "prompt_version": self.prompt_version,
            "model_version": self.model_version,
            "tool_versions": dict(sorted(self.tool_versions.items())),
            "mcp_versions": dict(sorted(self.mcp_versions.items())),
            "skill_versions": dict(sorted(self.skill_versions.items())),
            "knowledge_snapshot": self.knowledge_snapshot,
            "memory_namespace": self.memory_namespace,
            "policy_version": self.policy_version,
        }


@dataclass(frozen=True)
class ReleaseDraft:
    draft_id: str
    scope: ResourceScope
    components: RevisionComponentRefs
    author: str
    created_at: datetime
    provenance: Mapping[str, str] = field(default_factory=dict)

    def publish(self, *, revision_id: str, revision_version: str, ticket: str) -> "ImmutableRevision":
        if not ticket:
            raise ValueError("release_publish_ticket_required")
        return ImmutableRevision(
            revision_id=revision_id,
            revision_version=revision_version,
            scope=self.scope,
            components=self.components,
            provenance={**dict(self.provenance), "draft_id": self.draft_id, "ticket": ticket, "author": self.author},
            created_at=datetime.now(UTC),
        )


@dataclass(frozen=True)
class ImmutableRevision:
    revision_id: str
    revision_version: str
    scope: ResourceScope
    components: RevisionComponentRefs
    provenance: Mapping[str, str]
    created_at: datetime
    contract_version: str = P25_RELEASE_CONTRACT_VERSION

    @property
    def checksum(self) -> str:
        payload = {
            "revision_id": self.revision_id,
            "revision_version": self.revision_version,
            "scope": self.scope.normalized(),
            "components": self.components.public(),
            "provenance": dict(sorted(self.provenance.items())),
            "contract_version": self.contract_version,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()

    def public(self) -> dict[str, Any]:
        return {
            "revision_id": self.revision_id,
            "revision_version": self.revision_version,
            "scope": self.scope.normalized(),
            "components": self.components.public(),
            "provenance": dict(self.provenance),
            "checksum": self.checksum,
            "created_at": _aware(self.created_at).isoformat(),
            "immutable": True,
            "contract_version": self.contract_version,
        }


def diff_revisions(left: ImmutableRevision, right: ImmutableRevision) -> dict[str, tuple[Any, Any]]:
    left_values = left.components.public()
    right_values = right.components.public()
    return {key: (left_values.get(key), right_values.get(key)) for key in sorted(left_values) if left_values.get(key) != right_values.get(key)}


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)
