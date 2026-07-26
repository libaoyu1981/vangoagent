"""Phase 3 运行时集成测试：

- 管理员只读端点的角色门控（401/403/200）
- /v1/agent/profiles、/v1/agent/tool-catalog 按身份过滤 + system 工具重映射
- chat 的 profile/project 冲突与未知 profile → 400（模型调用前返回）
- M1：_project_key 单源命名空间解析优先级
- 审计行记录 agent_profile / profile_model

端点测试用 TestClient（不进入 lifespan，避免 MCP），并 monkeypatch 模块级 _identity 注入身份；
鉴权源固定为 yudao_permissions 以使过滤结果与配置无关、可确定性断言。
"""
import asyncio
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

import app.gateway.main as main
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.session_repo import SessionRepository
from vango_harness.context import Identity, RunContext
from vango_harness.messages import Message, Role


def _ident(roles, permissions):
    return Identity(user_id="u1", channel_user_id="u1", roles=list(roles), permissions=list(permissions))


def _patch_identity(monkeypatch, ident):
    async def _fake(request, fallback_user="demo-user"):
        return ident

    monkeypatch.setattr(main, "_identity", _fake)


def _force_permission_mode(monkeypatch):
    monkeypatch.setattr(main, "_AUTHZ_SOURCE", "yudao_permissions")
    monkeypatch.setattr(main, "_AUTHZ_FAIL_CLOSED", True)


@pytest.fixture
def client():
    return TestClient(main.app)


# ---- 管理员只读端点：角色门控 ----
def test_admin_profiles_requires_auth(monkeypatch, client):
    async def _none(request, fallback_user="demo-user"):
        return None

    monkeypatch.setattr(main, "_identity", _none)
    assert client.get("/v1/admin/agent/profiles").status_code == 401


def test_admin_profiles_forbidden_for_non_admin(monkeypatch, client):
    _patch_identity(monkeypatch, _ident(["viewer"], []))
    assert client.get("/v1/admin/agent/profiles").status_code == 403


def test_admin_profiles_ok_for_admin(monkeypatch, client):
    _patch_identity(monkeypatch, _ident(["admin"], ["*"]))
    resp = client.get("/v1/admin/agent/profiles")
    assert resp.status_code == 200
    assert resp.json()["data"]  # 至少有 biao / yanchang


# ---- 用户级 /v1/agent/profiles：按身份过滤 available_tool_names ----
def test_user_profiles_filtered_by_identity(monkeypatch, client):
    _force_permission_mode(monkeypatch)
    _patch_identity(monkeypatch, _ident(
        ["viewer"],
        ["agent:biao:notice:search", "agent:biao:notice:report", "agent:biao:notice:budget"],
    ))
    data = {p["key"]: p for p in client.get("/v1/agent/profiles").json()["data"]}

    assert data["biao"]["available"] is True
    assert data["biao"]["available_tool_names"]  # 有 biao 权 → 非空
    assert data["yanchang"]["available"] is False
    assert data["yanchang"]["available_tool_names"] == []  # 无 yanchang 权 → 空


# ---- 用户级 /v1/agent/tool-catalog：过滤 + system 工具重映射到运行时项目 ----
def test_user_profiles_project_query_is_project_scoped(monkeypatch, client):
    _force_permission_mode(monkeypatch)
    _patch_identity(monkeypatch, _ident(
        ["viewer"],
        ["agent:biao:notice:search", "agent:yanchang:transport:read"],
    ))

    resp = client.get("/v1/agent/profiles", params={"project": "biao"})

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["scope"]["project"] == "biao"
    assert {profile["project_code"] for profile in payload["data"]} == {"biao"}
    assert [profile["key"] for profile in payload["data"]] == ["biao"]


def test_user_tool_catalog_filters_and_remaps_system(monkeypatch, client):
    _force_permission_mode(monkeypatch)
    _patch_identity(monkeypatch, _ident(
        ["viewer"],
        ["agent:biao:notice:search", "agent:system:datetime:read"],
    ))
    resp = client.get("/v1/agent/tool-catalog", params={"project": "biao"})
    assert resp.status_code == 200
    names = {e["tool_name"] for e in resp.json()["data"]}

    assert "notice_search" in names      # biao 工具，有权
    assert "server_datetime" in names    # system 工具重映射到 biao 后有权
    assert "notice_report" not in names  # biao 工具但无权 → 被过滤
    assert "yc_record_plan" not in names  # 非 biao 项目工具不在该项目目录


def test_conversation_events_reads_thread_events_for_owner(monkeypatch, client, tmp_path):
    sessions = SessionRepository(str(tmp_path / "sessions.db"))
    events = RunEventRepository(str(tmp_path / "trace.db"))
    monkeypatch.setattr(main, "_SESSIONS", sessions)
    monkeypatch.setattr(main, "_RUN_EVENTS", events)
    _patch_identity(monkeypatch, _ident(["viewer"], ["agent:biao:notice:search"]))
    tenant_id = str(main.CFG["yudao"].get("tenant_id") or "default")

    sessions.create_conversation("u1", "hello", "biao", "cid-1", tenant_id=tenant_id)
    ctx = RunContext(
        run_id="run-1",
        thread_id="cid-1",
        tenant_id=tenant_id,
        identity=Identity(user_id="u1"),
        project="biao",
    )
    events.append(ctx, "run_started", {"project": "biao"})
    events.append(ctx, "final", {"content": "ok"})

    resp = client.get("/v1/conversations/cid-1/events")

    assert resp.status_code == 200
    rows = resp.json()["data"]
    assert [r["event_type"] for r in rows] == ["run_started", "final"]
    assert rows[0]["run_id"] == "run-1"


def test_conversation_events_forbidden_for_other_user(monkeypatch, client, tmp_path):
    sessions = SessionRepository(str(tmp_path / "sessions.db"))
    events = RunEventRepository(str(tmp_path / "trace.db"))
    monkeypatch.setattr(main, "_SESSIONS", sessions)
    monkeypatch.setattr(main, "_RUN_EVENTS", events)
    _patch_identity(monkeypatch, _ident(["viewer"], ["agent:biao:notice:search"]))
    tenant_id = str(main.CFG["yudao"].get("tenant_id") or "default")

    sessions.create_conversation("u2", "hello", "biao", "cid-2", tenant_id=tenant_id)
    ctx = RunContext(
        run_id="run-2",
        thread_id="cid-2",
        tenant_id=tenant_id,
        identity=Identity(user_id="u2"),
        project="biao",
    )
    events.append(ctx, "final", {"content": "secret"})

    resp = client.get("/v1/conversations/cid-2/events")

    assert resp.status_code == 403


# ---- chat：profile/project 冲突与未知 profile（模型调用前返回 400）----
def test_chat_rejects_profile_project_conflict(monkeypatch, client):
    _patch_identity(monkeypatch, _ident(["analyst"], ["*"]))
    resp = client.post(
        "/v1/chat",
        json={"message": "hi", "profile_key": "yanchang"},
        headers={"X-Vango-Project": "biao"},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"] == "profile_project_mismatch"


def test_chat_rejects_unknown_profile(monkeypatch, client):
    _patch_identity(monkeypatch, _ident(["analyst"], ["*"]))
    resp = client.post("/v1/chat", json={"message": "hi", "profile_key": "nope-not-real"})
    assert resp.status_code == 400
    assert resp.json()["detail"] == "unknown_profile"


# ---- M1：_project_key 单源命名空间解析优先级 ----
class _Req:
    def __init__(self, headers):
        self.headers = headers


def test_project_key_resolution_precedence():
    default = main._PROJECTS.default_key

    assert main._project_key(_Req({}), "yanchang") == "yanchang"  # 显式 profile_key 优先
    assert main._project_key(_Req({"x-vango-agent-profile": "yanchang"})) == "yanchang"  # 头其次
    assert main._project_key(_Req({"x-vango-project": "biao"})) == "biao"  # 再次 project 头
    assert main._project_key(_Req({})) == default  # 都没有 → 默认
    with pytest.raises(main.ScopeResolutionError, match="unknown_profile"):
        main._project_key(_Req({}), "does-not-exist")


def test_default_profile_follows_project_when_workspace_omits_selector():
    for project_key in ("biao", "yanchang", "jianyan", "baixingle"):
        profile = main._default_profile_for_project(project_key)
        assert profile is not None
        assert profile.key == project_key
        assert profile.project_code == project_key


# ---- 审计：记录 agent_profile / profile_model ----
def test_audit_records_agent_profile_and_model(tmp_path):
    from app.persistence.sqlite_repo import SqliteRepository
    from vango_harness.middleware.audit import AuditMiddleware

    db = str(tmp_path / "audit.db")
    mw = AuditMiddleware(SqliteRepository(db))
    ctx = RunContext(
        run_id="r", thread_id="t", project="yanchang",
        identity=_ident(["analyst"], ["agent:yanchang:plan:read"]),
    )
    ctx.state["agent_profile"] = "yanchang"
    ctx.state["profile_model"] = "glm-5.2"
    ctx.state["current_message"] = "q"

    asyncio.run(mw.after_agent(ctx, [Message(role=Role.ASSISTANT, content="a")]))

    conn = sqlite3.connect(db)
    body = conn.execute("select body from audit order by id desc limit 1").fetchone()[0]
    conn.close()
    row = json.loads(body)
    assert row["agent_profile"] == "yanchang"
    assert row["profile_model"] == "glm-5.2"
