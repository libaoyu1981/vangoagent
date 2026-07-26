import json
import sqlite3

from fastapi.testclient import TestClient

import app.gateway.main as main
from app.persistence.approval_repo import ApprovalRepository
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.sqlite_repo import SqliteRepository
from vango_harness.context import Identity, RunContext
from vango_harness.messages import ToolCall


class _FakeAdapters:
    def safe_dict(self):
        return {"registered": ["biao:safe_write"]}


class _FakeMcpManager:
    approval_adapters = _FakeAdapters()

    def safe_tools(self, *, project=None, include_disabled=True):
        rows = [
            {
                "tool_name": "mcp__biao__notice_search",
                "project_code": "biao",
                "enabled": True,
                "risk_level": "low",
                "side_effect": "read",
                "requires_approval": False,
                "sandbox_profile": "read_only",
                "network_access": "none",
                "disabled_reason": "",
                "health_status": "healthy",
                "source": "mcp",
                "mcp_server": "biao",
            },
            {
                "tool_name": "mcp__biao__write_plan",
                "project_code": "biao",
                "enabled": False,
                "risk_level": "high",
                "side_effect": "write",
                "requires_approval": True,
                "sandbox_profile": "high_risk_isolated",
                "network_access": "none",
                "disabled_reason": "missing_approval_adapter",
                "health_status": "disabled",
                "source": "mcp",
                "mcp_server": "biao",
            },
        ]
        if project:
            rows = [row for row in rows if row["project_code"] == project]
        if not include_disabled:
            rows = [row for row in rows if row["enabled"]]
        return rows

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


def _ident(roles=("admin",), tenant_id="tenant-a"):
    return Identity(
        user_id="admin-a",
        channel_user_id="admin-a",
        roles=list(roles),
        permissions=["*"] if "admin" in roles or "super_admin" in roles else [],
        attrs={"tenant_id": tenant_id, "tenant_source": "test"},
    )


def _patch_identity(monkeypatch, ident):
    async def _fake(request, fallback_user="demo-user"):
        return ident

    monkeypatch.setattr(main, "_identity", _fake)


def _ctx(tenant_id: str, user_id: str = "user-a") -> RunContext:
    return RunContext(
        run_id=f"run-{tenant_id}",
        trace_id=f"trace-{tenant_id}",
        request_id=f"req-{tenant_id}",
        thread_id=f"thread-{tenant_id}",
        tenant_id=tenant_id,
        identity=Identity(user_id=user_id, attrs={"tenant_id": tenant_id}),
        project="biao",
    )


def test_admin_approvals_are_tenant_scoped_and_redacted(monkeypatch, tmp_path):
    repo = ApprovalRepository(str(tmp_path / "approvals.db"))
    monkeypatch.setattr(main, "_APPROVALS", repo)
    _patch_identity(monkeypatch, _ident(tenant_id="tenant-a"))

    call = ToolCall(id="call-1", name="mcp__biao__write_plan", arguments={"token": "sk-plaintext"})
    a_row = repo.create_or_get(
        _ctx("tenant-a"),
        call,
        idempotency_key="same-a",
        draft={"preview": {"api_key": "sk-p0b-secret", "count": 1}},
    )
    repo.create_or_get(
        _ctx("tenant-b", user_id="user-b"),
        call,
        idempotency_key="same-b",
        draft={"preview": {"api_key": "sk-tenant-b-secret", "count": 1}},
    )

    resp = TestClient(main.app).get("/v1/admin/approvals", params={"project": "biao"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["tenant_id"] == "tenant-a"
    assert body["summary"]["pending"] == 1
    assert [row["approval_id"] for row in body["data"]] == [a_row["approval_id"]]
    payload = json.dumps(body, ensure_ascii=False)
    assert "sk-p0b-secret" not in payload
    assert "sk-tenant-b-secret" not in payload
    assert body["data"][0]["preview"]["api_key"] == "<redacted>"
    # RunTrace 深链关联键：admin DTO 恢复 run_id/thread_id（仅关联键，正文仍收窄）。
    assert body["data"][0]["run_id"] == "run-tenant-a"
    assert body["data"][0]["thread_id"] == "thread-tenant-a"
    assert "decision_reason" not in body["data"][0]


def test_control_plane_status_explains_mcp_budget_secret_and_ragflow_gates(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "_APPROVALS", ApprovalRepository(str(tmp_path / "approvals.db")))
    monkeypatch.setattr(main, "_MCP_MANAGER", _FakeMcpManager())
    _patch_identity(monkeypatch, _ident(tenant_id="tenant-a"))

    resp = TestClient(main.app).get(
        "/v1/admin/control-plane/status",
        params={"project": "biao", "profile_key": "biao"},
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["mcp"]["tools"]["missing_approval_adapter"] == 1
    assert data["mcp"]["tools"]["write_or_high_risk"] == 1
    assert data["budget"]["hard_gate"] is True
    assert data["budget"]["events"]["blocked"] == "budget_blocked"
    assert data["hard_requirements"]["http_oauth_mcp_open"] is False
    assert data["hard_requirements"]["ragflow_production_open"] is False
    assert data["p0c_ragflow_readiness"]["must_rerun_p0a_isolation_and_rag_acl"] is True
    assert "data" not in data["secrets"]


def test_control_plane_status_ops_redacts_backup_and_retention_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "_APPROVALS", ApprovalRepository(str(tmp_path / "approvals.db")))
    monkeypatch.setattr(main, "_MCP_MANAGER", _FakeMcpManager())
    _patch_identity(monkeypatch, _ident(tenant_id="tenant-a"))
    leaky_backup_status = {
        "integrity": {"ok": True, "checks": [{"path": "D:/server/data/audit.db", "ok": True}]},
        "last_report": {
            "ok": True,
            "backup_dir": "D:/server/data/backups/secret-dir",
            "copied": [
                {
                    "source": "D:/server/data/audit.db",
                    "dest": "D:/server/data/backups/audit.db",
                    "copied": True,
                }
            ],
        },
        "pg": {"dsn_present": False, "integrity_check": "readiness_check_only"},
    }
    leaky_checkpoint = {
        "schema_version": "p1h-2.retention-checkpoint.v1",
        "path": "D:/server/data/retention_checkpoints/tenant-a-1.json",
        "readable": False,
    }
    monkeypatch.setattr(main, "backup_status", lambda cfg: dict(leaky_backup_status))
    monkeypatch.setattr(main, "latest_checkpoint", lambda: dict(leaky_checkpoint))

    resp = TestClient(main.app).get(
        "/v1/admin/control-plane/status",
        params={"project": "biao", "profile_key": "biao"},
    )

    assert resp.status_code == 200
    ops = resp.json()["data"]["ops"]
    rendered = json.dumps(ops, ensure_ascii=False)
    assert "D:/server" not in rendered
    assert "secret-dir" not in rendered
    last_report = ops["backup"]["last_report"]
    assert last_report["backup_dir_included"] is False
    assert last_report["copied"][0]["source_included"] is False
    assert last_report["copied"][0]["dest_included"] is False
    assert ops["backup"]["integrity"]["ok"] is True
    assert ops["retention"]["latest_checkpoint"]["path_included"] is False
    assert ops["retention"]["latest_checkpoint"]["path_present"] is True


def test_secret_status_uses_redacted_preview_without_plaintext(monkeypatch):
    monkeypatch.setenv("GLM_API_KEY", "p0b-env-secret")
    _patch_identity(monkeypatch, _ident(tenant_id="tenant-a"))

    resp = TestClient(main.app).get("/v1/admin/secrets/status")

    assert resp.status_code == 200
    body = resp.json()
    payload = json.dumps(body, ensure_ascii=False)
    assert "p0b-env-secret" not in payload
    assert "GLM_API_KEY" in payload
    assert body["summary"]["total"] >= 1
    assert any(
        str(row["preview"]).startswith("<redacted:")
        for row in body["data"]
        if row["ref"] == "env://GLM_API_KEY"
    )


def test_secret_status_project_query_excludes_other_project_secretrefs(monkeypatch):
    monkeypatch.setenv("BIAO_PG_DSN", "postgresql://biao-secret")
    monkeypatch.setenv("YANCHANG_PG_DSN", "postgresql://yanchang-secret")
    _patch_identity(monkeypatch, _ident(tenant_id="tenant-a"))

    resp = TestClient(main.app).get("/v1/admin/secrets/status", params={"project": "biao"})

    assert resp.status_code == 200
    payload = json.dumps(resp.json(), ensure_ascii=False)
    assert "biao.pg_dsn" in payload
    assert "BIAO_PG_DSN" in payload
    assert "postgresql://biao-secret" not in payload
    assert "yanchang.pg_dsn" not in payload
    assert "YANCHANG_PG_DSN" not in payload
    assert "postgresql://yanchang-secret" not in payload


def test_skill_proposals_project_query_excludes_other_projects(monkeypatch):
    class _FakeSkillSupplyChain:
        def list(self):
            return [
                {
                    "proposal_id": "p-biao",
                    "status": "installed",
                    "project": "biao",
                    "manifest": {"project": "biao", "metadata": {"vango": {"project": "biao"}}},
                    "install_options": {"project": "biao", "permission_codes": ["agent:biao:skill:run"]},
                },
                {
                    "proposal_id": "p-baixingle",
                    "status": "installed",
                    "project": "baixingle",
                    "manifest": {"project": "baixingle", "metadata": {"vango": {"project": "baixingle"}}},
                    "install_options": {
                        "project": "baixingle",
                        "permission_codes": ["agent:baixingle:skill:run"],
                    },
                },
            ]

        def status(self):
            return {"total": 2, "installed": 2}

    monkeypatch.setattr(main, "_SKILL_SUPPLY_CHAIN", _FakeSkillSupplyChain())
    _patch_identity(monkeypatch, _ident(tenant_id="tenant-a"))

    resp = TestClient(main.app).get("/v1/admin/skills/proposals", params={"project": "biao"})

    assert resp.status_code == 200
    body = resp.json()
    assert [row["proposal_id"] for row in body["data"]] == ["p-biao"]
    payload = json.dumps(body, ensure_ascii=False)
    assert "baixingle" not in payload
    assert body["summary"]["total"] == 1
    assert body["summary"]["installed"] == 1


def test_control_plane_admin_endpoints_require_admin(monkeypatch):
    _patch_identity(monkeypatch, _ident(roles=("viewer",), tenant_id="tenant-a"))

    client = TestClient(main.app)

    for path in (
        "/v1/admin/approvals",
        "/v1/admin/budget/status",
        "/v1/admin/secrets/status",
        "/v1/admin/control-plane/status",
        "/v1/admin/readiness-summary",
    ):
        resp = client.get(path)
        assert resp.status_code == 403


def test_skill_reload_records_audit_and_runtrace(monkeypatch, tmp_path):
    db = str(tmp_path / "control.db")
    monkeypatch.setattr(main, "_REPO", SqliteRepository(db))
    monkeypatch.setattr(main, "_RUN_EVENTS", RunEventRepository(db))
    _patch_identity(monkeypatch, _ident(tenant_id="tenant-a"))

    resp = TestClient(main.app).post("/v1/admin/skills/reload")

    assert resp.status_code == 200
    events = main._RUN_EVENTS.list_by_thread("tenant-a", "http:admin:skill")
    assert any(row["event_type"] == "skill_reloaded" for row in events)

    conn = sqlite3.connect(db)
    body = conn.execute("select body from audit order by id desc limit 1").fetchone()[0]
    conn.close()
    audit = json.loads(body)
    assert audit["intent"] == "skill_reloaded"
    assert audit["tool_trace"][0]["http_action"] == "skill_reloaded"
