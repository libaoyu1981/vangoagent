from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable

from ..context import RunContext
from ..messages import ToolResult

SideEffect = Literal["none", "read", "write"]
AuditLevel = Literal["none", "standard", "high"]
RiskLevel = Literal["low", "medium", "high"]
SandboxProfile = Literal["none", "read_only", "workspace_rw", "network_off", "network_allowlist", "high_risk_isolated"]
NetworkAccess = Literal["none", "allowlist"]

SANDBOX_PROFILES: set[str] = {
    "none",
    "read_only",
    "workspace_rw",
    "network_off",
    "network_allowlist",
    "high_risk_isolated",
}
NETWORK_ACCESS_LEVELS: set[str] = {"none", "allowlist"}


@dataclass(frozen=True)
class ToolMetadata:
    risk_level: RiskLevel = "medium"
    data_domains: tuple[str, ...] = ()
    side_effect: SideEffect = "read"
    requires_approval: bool = False
    idempotency_key: str | None = None
    timeout_ms: int | None = None
    rate_limit: str | None = None
    audit_level: AuditLevel = "standard"
    sandbox_profile: SandboxProfile | None = None
    network_access: NetworkAccess = "none"
    network_allowlist: tuple[str, ...] = ()
    network_deny_reason: str = ""


def get_tool_metadata(tool: object) -> ToolMetadata:
    meta = getattr(tool, "metadata", None)
    if isinstance(meta, ToolMetadata):
        return meta
    return ToolMetadata()


def has_explicit_tool_metadata(tool: object) -> bool:
    """Return whether a tool declared trusted metadata instead of using defaults."""

    return isinstance(getattr(tool, "metadata", None), ToolMetadata)


@runtime_checkable
class Tool(Protocol):
    name: str
    description: str
    parameters: dict

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult: ...


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def unregister(self, name: str) -> None:
        self._tools.pop(name, None)

    def get(self, name: str) -> Tool:
        return self._tools[name]

    def names(self) -> list[str]:
        return list(self._tools.keys())

    def schemas_for(self, ctx: RunContext) -> list[dict]:
        allowed = ctx.state.get("allowed_tools")
        tools = list(self._tools.values())
        if allowed is not None:
            tools = [tool for tool in tools if tool.name in allowed]
        schemas: list[dict[str, Any]] = []
        for tool in tools:
            dynamic = getattr(tool, "schema_for", None) or getattr(tool, "tool_schema", None)
            if callable(dynamic):
                schema = dynamic(ctx)
                if schema:
                    schemas.append(schema)
                continue
            schemas.append({
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            })
        return schemas
