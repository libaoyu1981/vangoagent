import asyncio

import pytest

from app.mcp.manager import McpManager
from app.mcp.registry import load_mcp_config, mcp_registration_name
from vango_harness.tools.mcp_bridge import MCPBridge


class _Project:
    key = "biao"
    mcp_rls_attrs = ("region_scope",)


class _Projects:
    def get(self, key):
        return _Project() if key == "biao" else None


def _spec(tool_metadata=None, **overrides):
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
                "tool_metadata": tool_metadata
                or {
                    "notice_search": {
                        "permission_codes": ["agent:biao:notice:search"],
                    "risk_level": "low",
                    "side_effect": "read",
                    "sandbox_profile": "read_only",
                    "network_access": "none",
                    "data_domains": ["biao.notice"],
                }
                },
                **overrides,
            }
        ]
    }
    return load_mcp_config(data)[0]


def _params(spec):
    return MCPBridge([spec.bridge_config()], cwd="D:/vango/vangoagent")._params(spec.bridge_config())


def test_mcp_bridge_env_is_allowlisted(monkeypatch):
    monkeypatch.setenv("SHOULD_NOT_LEAK", "secret")
    server = {
        "command": "python",
        "command_allowlist": ["python"],
        "args": [],
        "env_allowlist": ["PYTHONUTF8"],
        "env": {"EXPLICIT": "1"},
    }

    params = MCPBridge([server], cwd="D:/workspace")._params(server)

    assert "SHOULD_NOT_LEAK" not in params.env
    assert params.env["PYTHONPATH"] == "D:/workspace"
    assert params.env["EXPLICIT"] == "1"


def test_mcp_bridge_rejects_command_not_in_allowlist():
    server = {"command": "python", "command_allowlist": ["node"], "args": []}

    with pytest.raises(ValueError):
        MCPBridge([server], cwd="D:/workspace")._params(server)


def test_mcp_manager_namespaces_and_enables_permission_mapped_read_tool():
    spec = _spec()
    manager = McpManager([spec], cwd="D:/vango/vangoagent", projects=_Projects())

    descriptor, proxy = manager.build_tool_from_remote(
        spec,
        {"name": "notice_search", "description": "search", "parameters": {"type": "object"}},
        _params(spec),
        existing_names={"notice_search"},
    )

    assert descriptor.enabled is True
    assert descriptor.registration_name == "mcp__biao__notice_search"
    assert descriptor.registration_name != "notice_search"
    assert descriptor.permission_codes == ("agent:biao:notice:search",)
    assert descriptor.supports_rls is True
    assert proxy is not None
    assert proxy.name == descriptor.registration_name
    assert proxy.mcp_tool_name == "notice_search"
    assert proxy.metadata.risk_level == "low"


def test_mcp_manager_disables_unmapped_tool():
    spec = _spec(tool_metadata={})
    manager = McpManager([spec], cwd="D:/vango/vangoagent", projects=_Projects())

    descriptor, proxy = manager.build_tool_from_remote(
        spec,
        {"name": "unmapped", "description": "", "parameters": {}},
        _params(spec),
        existing_names=set(),
    )

    assert descriptor.enabled is False
    assert descriptor.disabled_reason == "missing_permission_mapping"
    assert proxy is None


def test_mcp_manager_disables_write_or_high_tool_without_approval_adapter():
    spec = _spec(
        tool_metadata={
            "write_plan": {
                "permission_codes": ["agent:biao:notice:write"],
                "risk_level": "high",
                "side_effect": "write",
                "sandbox_profile": "high_risk_isolated",
            }
        }
    )
    manager = McpManager([spec], cwd="D:/vango/vangoagent", projects=_Projects())

    descriptor, proxy = manager.build_tool_from_remote(
        spec,
        {"name": "write_plan", "description": "", "parameters": {}},
        _params(spec),
        existing_names=set(),
    )

    assert descriptor.enabled is False
    assert descriptor.metadata.requires_approval is True
    assert descriptor.disabled_reason == "missing_approval_adapter"
    assert proxy is None


def test_mcp_manager_disables_high_risk_tool_without_sandbox_profile():
    spec = _spec(
        tool_metadata={
            "write_plan": {
                "permission_codes": ["agent:biao:notice:write"],
                "risk_level": "high",
                "side_effect": "write",
            }
        }
    )
    manager = McpManager([spec], cwd="D:/vango/vangoagent", projects=_Projects())

    descriptor, proxy = manager.build_tool_from_remote(
        spec,
        {"name": "write_plan", "description": "", "parameters": {}},
        _params(spec),
        existing_names=set(),
    )

    assert descriptor.enabled is False
    assert descriptor.disabled_reason == "missing_sandbox_profile"
    assert descriptor.metadata.sandbox_profile is None
    assert proxy is None


def test_mcp_manager_disables_network_tool_without_allowlist():
    spec = _spec(
        tool_metadata={
            "web_fetch": {
                "permission_codes": ["agent:biao:notice:search"],
                "risk_level": "medium",
                "side_effect": "read",
                "sandbox_profile": "network_allowlist",
                "network_access": "allowlist",
            }
        }
    )
    manager = McpManager([spec], cwd="D:/vango/vangoagent", projects=_Projects())

    descriptor, proxy = manager.build_tool_from_remote(
        spec,
        {"name": "web_fetch", "description": "", "parameters": {}},
        _params(spec),
        existing_names=set(),
    )

    assert descriptor.enabled is False
    assert descriptor.disabled_reason == "missing_network_allowlist"
    assert proxy is None


def test_mcp_manager_disables_name_collision():
    spec = _spec()
    manager = McpManager([spec], cwd="D:/vango/vangoagent", projects=_Projects())
    collision = mcp_registration_name("biao", "notice_search")

    descriptor, proxy = manager.build_tool_from_remote(
        spec,
        {"name": "notice_search", "description": "", "parameters": {}},
        _params(spec),
        existing_names={collision},
    )

    assert descriptor.enabled is False
    assert descriptor.disabled_reason == "tool_name_collision"
    assert proxy is None


def test_mcp_manager_only_internal_stdio_servers_are_callable():
    spec = _spec(trust_level="external")
    manager = McpManager([spec], cwd="D:/vango/vangoagent", projects=_Projects())

    proxies = asyncio.run(manager.discover_enabled_servers(existing_tool_names=[]))

    assert proxies == []
    assert manager.health["biao"].status == "disabled"
    assert manager.health["biao"].last_error == "unsupported_trust_level"
