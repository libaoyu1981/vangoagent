from __future__ import annotations

from vango_harness.messages import ToolCall, ToolResult
from vango_harness.run_events import record_run_event
from vango_harness.tools.base import get_tool_metadata

from .base import Middleware


class SandboxMiddleware(Middleware):
    """Runtime fail-closed guard for sandbox declarations."""

    def __init__(self, registry):
        self.registry = registry

    async def wrap_tool_call(self, ctx, call: ToolCall, call_next):
        tool = self.registry.get(call.name)
        meta = get_tool_metadata(tool)
        reason = sandbox_denial_reason(meta)
        if reason:
            payload = {
                "tool_name": call.name,
                "reason": reason,
                "risk_level": meta.risk_level,
                "side_effect": meta.side_effect,
                "sandbox_profile": meta.sandbox_profile,
                "network_access": meta.network_access,
            }
            await record_run_event(ctx, "sandbox_blocked", payload)
            return ToolResult(
                tool_call_id=call.id,
                is_error=True,
                content=f"Tool {call.name} blocked by sandbox policy: {reason}.",
                meta={"sandbox_blocked": True, **payload},
            )
        return await call_next()


def sandbox_denial_reason(meta) -> str:
    if (meta.risk_level == "high" or meta.side_effect == "write") and not meta.sandbox_profile:
        return "missing_sandbox_profile"
    if meta.network_access == "allowlist" and not meta.network_allowlist:
        return "missing_network_allowlist"
    return ""
