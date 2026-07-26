"""P27 Fleet/Assets inventory proof."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.operate.contracts import OperateScope, SourceStamp


class AssetKind(StrEnum):
    AGENT = "Agent"
    ENDPOINT = "Endpoint"
    MODEL = "Model"
    TOOL = "Tool"
    MCP = "MCP"
    SKILL = "Skill"
    KNOWLEDGE = "Knowledge"
    MEMORY = "Memory"
    AUTOMATION = "Automation"
    IM = "IM"


@dataclass(frozen=True)
class FleetAsset:
    asset_id: str
    kind: AssetKind
    owner: str
    scope: OperateScope
    environment_mode: str
    binding: str
    version: str
    status: str
    risk: str
    classification: str
    dependency: str
    last_used: str
    allowed_actions: tuple[str, ...]
    private_provider_id: str | None = None
    secret_ref: str | None = None
    internal_endpoint: str | None = None
    private_dataset_document_index_id: str | None = None

    def public(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "kind": self.kind.value,
            "owner": self.owner,
            "scope": self.scope.public(),
            "environment_mode": self.environment_mode,
            "binding": self.binding,
            "version": self.version,
            "status": self.status,
            "risk": self.risk,
            "classification": self.classification,
            "dependency": self.dependency,
            "last-used": self.last_used,
            "allowed_actions": list(self.allowed_actions),
            "private asset ID redaction": True,
            "private_provider_id": None,
            "SecretRef": None,
            "internal_endpoint": None,
            "private_dataset_document_index_id": None,
        }


@dataclass(frozen=True)
class FleetInventory:
    scope: OperateScope
    stamp: SourceStamp
    assets: tuple[FleetAsset, ...]
    limit: int
    has_more: bool

    def public(self) -> dict[str, Any]:
        return {
            "scope": self.scope.public(),
            "source": self.stamp.public(),
            "items": [asset.public() for asset in self.assets[: self.limit]],
            "limit": self.limit,
            "has_more": self.has_more,
            "cursor/virtualization": True,
        }
