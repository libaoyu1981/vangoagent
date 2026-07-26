from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from vango_harness.context import RunContext
from vango_harness.messages import ToolResult


@runtime_checkable
class McpApprovalAdapter(Protocol):
    async def prepare_approval(self, tool: Any, args: dict, ctx: RunContext) -> dict:
        ...

    async def commit_approval(self, tool: Any, approval: dict, ctx: RunContext) -> ToolResult:
        ...


class McpApprovalAdapterRegistry:
    """Explicit allowlist for MCP tools that may pass write/high approval gates."""

    def __init__(self, adapters: dict[str, McpApprovalAdapter] | None = None):
        self._adapters: dict[str, McpApprovalAdapter] = {}
        for key, adapter in (adapters or {}).items():
            self.register(key, adapter)

    def register(self, key: str, adapter: McpApprovalAdapter) -> None:
        self._adapters[str(key)] = adapter

    def get(self, server_name: str, tool_name: str) -> McpApprovalAdapter | None:
        keys = (
            f"{server_name}:{tool_name}",
            f"{server_name}:*",
            f"*:{tool_name}",
            "*:*",
        )
        for key in keys:
            adapter = self._adapters.get(key)
            if adapter is not None:
                return adapter
        return None

    def has_adapter(self, server_name: str, tool_name: str) -> bool:
        return self.get(server_name, tool_name) is not None

    def safe_dict(self) -> dict:
        return {"registered": sorted(self._adapters)}
