from __future__ import annotations

import asyncio

from app.mcp.approval_adapters import McpApprovalAdapterRegistry
from app.mcp.manager import McpManager
from app.mcp.registry import load_mcp_config
from vango_harness.context import Identity, RunContext
from vango_harness.messages import ToolResult
from vango_harness.tools.mcp_bridge import MCPBridge


class _Adapter:
    async def prepare_approval(self, tool, args, ctx):
        return {
            "idempotency_key": "write-plan-1",
            "message": "pending",
            "preview": {"mcp_server": tool.server_name, "mcp_tool": tool.mcp_tool_name, "args": args},
        }

    async def commit_approval(self, tool, approval, ctx):
        return ToolResult(tool_call_id=approval.get("tool_call_id") or "", content="committed", meta={"ok": True})


def _spec():
    data = {
        "servers": [
            {
                "name": "biao",
                "project": "biao",
                "transport": "stdio",
                "trust_level": "internal",
                "command": "python",
                "command_allowlist": ["python"],
                "args": ["-m", "app.projects.biao.mcp_server"],
                "tool_metadata": {
                    "write_plan": {
                        "permission_codes": ["agent:biao:notice:write"],
                        "risk_level": "high",
                        "side_effect": "write",
                        "sandbox_profile": "high_risk_isolated",
                        "network_access": "none",
                    }
                },
            }
        ]
    }
    return load_mcp_config(data)[0]


def _params(spec):
    return MCPBridge([spec.bridge_config()], cwd="D:/vango/vangoagent")._params(spec.bridge_config())


def test_mcp_write_high_tool_requires_explicit_adapter():
    spec = _spec()
    manager = McpManager([spec])

    descriptor, proxy = manager.build_tool_from_remote(
        spec,
        {"name": "write_plan", "description": "", "parameters": {}},
        _params(spec),
        existing_names=set(),
    )

    assert descriptor.enabled is False
    assert descriptor.disabled_reason == "missing_approval_adapter"
    assert proxy is None


def test_mcp_write_high_tool_with_adapter_supports_approval_flow():
    spec = _spec()
    adapters = McpApprovalAdapterRegistry({"biao:write_plan": _Adapter()})
    manager = McpManager([spec], approval_adapters=adapters)

    descriptor, proxy = manager.build_tool_from_remote(
        spec,
        {"name": "write_plan", "description": "write", "parameters": {"type": "object"}},
        _params(spec),
        existing_names=set(),
    )

    ctx = RunContext(run_id="r", thread_id="t", identity=Identity(user_id="u"), project="biao")
    draft = asyncio.run(proxy.prepare_approval({"x": 1}, ctx))
    committed = asyncio.run(proxy.commit_approval({"tool_call_id": "c1"}, ctx))

    assert descriptor.enabled is True
    assert proxy is not None
    assert proxy.metadata.requires_approval is True
    assert draft["preview"]["mcp_tool"] == "write_plan"
    assert committed.content == "committed"
