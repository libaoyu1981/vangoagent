"""P13 Environment and Binding registry contract proof."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from app.gateway.resource_scope import EnvironmentMode


class EnvironmentRegistryError(RuntimeError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class EnvironmentRecord:
    environment_id: str
    tenant_id: str
    project_id: str
    name: str
    status: str = "import_preview"

    def __post_init__(self) -> None:
        if not self.environment_id:
            raise EnvironmentRegistryError("ENVIRONMENT_ID_REQUIRED", "environment_id is required")


@dataclass(frozen=True, slots=True)
class EnvironmentBinding:
    binding_id: str
    tenant_id: str
    project_id: str
    environment_id: str | None
    environment_mode: EnvironmentMode
    tool_versions: Mapping[str, str]
    mcp_versions: Mapping[str, str]
    model_versions: Mapping[str, str]
    knowledge_snapshots: Mapping[str, str]
    memory_namespaces: Mapping[str, str]
    policy_versions: Mapping[str, str]
    secret_refs: Mapping[str, str]
    network_grants: Mapping[str, str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "environment_mode", EnvironmentMode(self.environment_mode))
        if self.environment_mode == EnvironmentMode.BINDING_REQUIRED and not self.environment_id:
            raise EnvironmentRegistryError("ENVIRONMENT_REQUIRED", "binding_required needs explicit environment_id")
        if self.environment_mode != EnvironmentMode.NONE and not self.environment_id:
            raise EnvironmentRegistryError(
                "EMPTY_ENVIRONMENT_NOT_SHARED_WRITABLE",
                "empty environment_id is not a shared writable namespace",
            )

    def public(self) -> dict[str, Any]:
        return {
            "binding_id": self.binding_id,
            "tenant_id": self.tenant_id,
            "project_id": self.project_id,
            "environment_id": self.environment_id,
            "environment_mode": self.environment_mode.value,
            "tool_versions": dict(self.tool_versions),
            "mcp_versions": dict(self.mcp_versions),
            "model_versions": dict(self.model_versions),
            "knowledge_snapshots": dict(self.knowledge_snapshots),
            "memory_namespaces": dict(self.memory_namespaces),
            "policy_versions": dict(self.policy_versions),
            "secret_ref_count": len(self.secret_refs),
            "network_grants": dict(self.network_grants),
        }


class InMemoryEnvironmentRegistry:
    def __init__(self) -> None:
        self._environments: dict[str, EnvironmentRecord] = {}
        self._bindings: dict[str, EnvironmentBinding] = {}

    def add_environment(self, record: EnvironmentRecord) -> EnvironmentRecord:
        self._environments[record.environment_id] = record
        return record

    def add_binding(self, binding: EnvironmentBinding) -> EnvironmentBinding:
        if binding.environment_id and binding.environment_id not in self._environments:
            raise EnvironmentRegistryError("UNKNOWN_ENVIRONMENT", "binding references unknown environment")
        self._bindings[binding.binding_id] = binding
        return binding
