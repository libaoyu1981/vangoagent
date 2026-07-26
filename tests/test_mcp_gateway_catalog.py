from fastapi.testclient import TestClient

import app.gateway.main as main
from vango_harness.context import Identity


class _FakeMcpManager:
    def catalog_entries(self, project=None, include_disabled=True):
        rows = [
            {
                "tool_name": "mcp__biao__notice_search",
                "display_name": "notice_search",
                "project_code": "biao",
                "required_permission": "agent:biao:notice:search",
                "required_permissions": ["agent:biao:notice:search"],
                "group": "mcp",
                "action": "use",
                "risk_level": "low",
                "data_domains": ["biao.notice"],
                "supports_audit": True,
                "supports_rls": True,
                "enabled": True,
                "sort": 900,
                "surface": "tool",
                "description": "MCP search",
                "source": "mcp",
                "mcp_server": "biao",
                "mcp_transport": "stdio",
                "mcp_tool": "notice_search",
                "health_status": "healthy",
                "requires_approval": False,
                "side_effect": "read",
                "audit_level": "standard",
                "sandbox_profile": "read_only",
                "network_access": "none",
                "disabled_reason": "",
            },
            {
                "tool_name": "mcp__biao__write_plan",
                "display_name": "write_plan",
                "project_code": "biao",
                "required_permission": "agent:biao:notice:write",
                "required_permissions": ["agent:biao:notice:write"],
                "group": "mcp",
                "action": "use",
                "risk_level": "high",
                "data_domains": ["biao.notice"],
                "supports_audit": True,
                "supports_rls": True,
                "enabled": False,
                "sort": 900,
                "surface": "tool",
                "description": "disabled write",
                "source": "mcp",
                "mcp_server": "biao",
                "mcp_transport": "stdio",
                "mcp_tool": "write_plan",
                "health_status": "disabled",
                "requires_approval": True,
                "side_effect": "write",
                "audit_level": "high",
                "sandbox_profile": "high_risk_isolated",
                "network_access": "none",
                "disabled_reason": "missing_approval_adapter",
            },
        ]
        if project:
            rows = [row for row in rows if row["project_code"] == project]
        if not include_disabled:
            rows = [row for row in rows if row["enabled"]]
        return rows

    def safe_tools(self, project=None, include_disabled=True):
        return self.catalog_entries(project=project, include_disabled=include_disabled)

    def safe_servers(self):
        return [
            {
                "name": "biao",
                "display_name": "Biao MCP",
                "project": "biao",
                "transport": "stdio",
                "enabled": True,
                "trust_level": "internal",
                "health": {"name": "biao", "status": "healthy", "tool_count": 1},
            }
        ]

    def readiness(self, *, required=False):
        return {"ok": True, "required": required, "servers": self.safe_servers(), "tool_count": 1}


def _ident(roles, permissions):
    return Identity(user_id="u1", channel_user_id="u1", roles=list(roles), permissions=list(permissions))


def _patch_identity(monkeypatch, ident):
    async def _fake(request, fallback_user="demo-user"):
        return ident

    monkeypatch.setattr(main, "_identity", _fake)


def _install_fake_mcp(monkeypatch):
    monkeypatch.setattr(main, "_MCP_MANAGER", _FakeMcpManager())
    monkeypatch.setattr(main, "_AUTHZ_SOURCE", "yudao_permissions")
    monkeypatch.setattr(main, "_AUTHZ_FAIL_CLOSED", True)
    permissions = dict(main._TOOL_PERMISSIONS)
    permissions["mcp__biao__notice_search"] = ["agent:biao:notice:search"]
    permissions["mcp__biao__write_plan"] = ["agent:biao:notice:write"]
    monkeypatch.setattr(main, "_TOOL_PERMISSIONS", permissions)


def test_admin_tool_catalog_merges_mcp_disabled_entries(monkeypatch):
    _install_fake_mcp(monkeypatch)
    _patch_identity(monkeypatch, _ident(["admin"], ["*"]))

    resp = TestClient(main.app).get("/v1/admin/agent/tool-catalog", params={"project": "biao"})

    assert resp.status_code == 200
    rows = {row["tool_name"]: row for row in resp.json()["data"]}
    assert rows["mcp__biao__notice_search"]["source"] == "mcp"
    assert rows["mcp__biao__write_plan"]["enabled"] is False
    assert rows["mcp__biao__write_plan"]["disabled_reason"] == "missing_approval_adapter"


def test_user_tool_catalog_filters_mcp_by_rbac(monkeypatch):
    _install_fake_mcp(monkeypatch)
    _patch_identity(monkeypatch, _ident(["viewer"], ["agent:biao:notice:search"]))

    resp = TestClient(main.app).get("/v1/agent/tool-catalog", params={"project": "biao"})

    assert resp.status_code == 200
    names = {row["tool_name"] for row in resp.json()["data"]}
    assert "mcp__biao__notice_search" in names
    assert "mcp__biao__write_plan" not in names


def test_mcp_server_endpoints_are_read_only_and_sanitized(monkeypatch):
    _install_fake_mcp(monkeypatch)
    _patch_identity(monkeypatch, _ident(["admin"], ["*"]))

    resp = TestClient(main.app).get("/v1/admin/mcp/servers")

    assert resp.status_code == 200
    row = resp.json()["data"][0]
    assert row["name"] == "biao"
    assert "env" not in row
    assert row["health"]["status"] == "healthy"


def test_ready_includes_mcp_dependency(monkeypatch):
    _install_fake_mcp(monkeypatch)

    resp = TestClient(main.app).get("/ready")

    assert resp.status_code == 200
    data = resp.json()
    assert data["dependencies"]["mcp"]["tool_count"] == 1
