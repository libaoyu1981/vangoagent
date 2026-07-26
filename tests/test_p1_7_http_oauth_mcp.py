from __future__ import annotations

import asyncio

from app.mcp.approval_adapters import McpApprovalAdapterRegistry
from app.mcp.manager import McpManager
from app.mcp.registry import load_mcp_config
from vango_harness.context import Identity, RunContext
from vango_harness.messages import ToolResult


class _Adapter:
    async def prepare_approval(self, tool, args, ctx):
        return {"idempotency_key": "safe", "preview": {"mcp_tool": tool.mcp_tool_name}}

    async def commit_approval(self, tool, approval, ctx):
        return ToolResult(tool_call_id=approval.get("tool_call_id") or "", content="ok")


def _spec(*, auth=None, beta_scope=None, kill_switch=False, tool_meta=None):
    data = {
        "servers": [
            {
                "name": "beta_http",
                "display_name": "Beta HTTP MCP",
                "enabled": True,
                "project": "biao",
                "transport": "http",
                "trust_level": "trusted_beta",
                "url": "https://mcp.example/mcp",
                "allowed_base_urls": ["https://mcp.example"],
                "beta_enabled": True,
                "beta_scope": beta_scope or {
                    "tenant_ids": ["tenant-a"],
                    "projects": ["biao"],
                    "profile_keys": ["biao"],
                },
                "auth": auth or {"type": "none"},
                "kill_switch": kill_switch,
                "rate_limit_per_minute": 5,
                "static_tools": [
                    {
                        "name": "lookup",
                        "description": "Lookup",
                        "parameters": {"type": "object"},
                    }
                ],
                "tool_metadata": {
                    "lookup": tool_meta or {
                        "permission_codes": ["agent:biao:http:lookup"],
                        "risk_level": "low",
                        "side_effect": "read",
                        "sandbox_profile": "network_allowlist",
                        "network_access": "allowlist",
                        "network_allowlist": ["https://mcp.example"],
                    }
                },
            }
        ]
    }
    return load_mcp_config(data)[0]


def test_http_mcp_beta_static_tool_registers_only_with_scope_allowlist():
    manager = McpManager([_spec()])

    proxies = asyncio.run(manager.discover_enabled_servers())

    assert len(proxies) == 1
    descriptor = manager.descriptors[0]
    assert descriptor.enabled is True
    assert descriptor.transport == "http"
    assert descriptor.metadata.network_access == "allowlist"
    server = manager.safe_servers()[0]
    assert server["beta_enabled"] is True
    assert server["oauth_secret_included"] is False
    assert server["beta_scope"]["tenant_ids"] == ["tenant-a"]


def test_http_mcp_beta_requires_oauth_secretref_when_oauth_enabled():
    manager = McpManager([_spec(auth={"type": "oauth_bearer"})])

    asyncio.run(manager.discover_enabled_servers())

    assert manager.descriptors[0].enabled is False
    assert manager.descriptors[0].disabled_reason == "missing_oauth_secret_ref"
    assert manager.safe_servers()[0]["health"]["status"] == "disabled"


def test_http_mcp_write_tool_without_adapter_is_disabled():
    manager = McpManager([
        _spec(
            tool_meta={
                "permission_codes": ["agent:biao:http:write"],
                "risk_level": "high",
                "side_effect": "write",
                "sandbox_profile": "high_risk_isolated",
                "network_access": "allowlist",
                "network_allowlist": ["https://mcp.example"],
            }
        )
    ])

    asyncio.run(manager.discover_enabled_servers())

    assert manager.descriptors[0].enabled is False
    assert manager.descriptors[0].disabled_reason == "missing_approval_adapter"


def test_http_mcp_write_tool_with_adapter_can_register():
    adapters = McpApprovalAdapterRegistry({"beta_http:lookup": _Adapter()})
    manager = McpManager([
        _spec(
            tool_meta={
                "permission_codes": ["agent:biao:http:write"],
                "risk_level": "high",
                "side_effect": "write",
                "sandbox_profile": "high_risk_isolated",
                "network_access": "allowlist",
                "network_allowlist": ["https://mcp.example"],
            }
        )
    ], approval_adapters=adapters)

    proxies = asyncio.run(manager.discover_enabled_servers())

    assert manager.descriptors[0].enabled is True
    assert proxies[0].metadata.requires_approval is True


def test_http_mcp_server_kill_switch_disables_tools():
    manager = McpManager([_spec(kill_switch=True)])

    asyncio.run(manager.discover_enabled_servers())

    assert manager.descriptors[0].enabled is False
    assert manager.descriptors[0].disabled_reason == "server_kill_switch"


def test_http_mcp_runtime_blocks_non_beta_tenant_before_network_call():
    manager = McpManager([_spec()])
    proxy = asyncio.run(manager.discover_enabled_servers())[0]
    ctx = RunContext(
        run_id="run-1",
        thread_id="thread-1",
        tenant_id="tenant-b",
        identity=Identity(user_id="u1", attrs={"tenant_id": "tenant-b"}),
        project="biao",
    )
    ctx.state["profile_key"] = "biao"

    result = asyncio.run(proxy.invoke({"q": "x"}, ctx))

    assert result.is_error is True
    assert result.meta["reason"] == "beta_scope_blocked"
    assert result.meta["scope_reason"] == "tenant_not_allowlisted"
    assert result.meta["oauth_token_included"] is False
