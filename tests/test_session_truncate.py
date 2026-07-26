"""会话 truncate（编辑重发/重生成的服务端历史截断，避免重复轮次留库）。"""
from fastapi.testclient import TestClient

import app.gateway.main as main
from app.persistence.session_repo import SessionRepository
from vango_harness.context import Identity


def test_truncate_keeps_first_n(tmp_path):
    r = SessionRepository(str(tmp_path / "s.db"))
    r.create_conversation("u1", "t", "biao", "c1")
    for i in range(4):
        r.add_message("c1", "user" if i % 2 == 0 else "assistant", f"m{i}")
    assert len(r.list_messages("c1")) == 4

    r.truncate("c1", 2)  # 保留前 2 条
    assert [m["content"] for m in r.list_messages("c1")] == ["m0", "m1"]

    r.truncate("c1", 5)  # keep > 现有条数：无操作
    assert len(r.list_messages("c1")) == 2

    r.truncate("c1", 0)  # 全删
    assert r.list_messages("c1") == []


def test_pin_ordering(tmp_path):
    r = SessionRepository(str(tmp_path / "p.db"))
    r.create_conversation("u1", "A", "biao", "c1")
    r.create_conversation("u1", "B", "biao", "c2")
    r.set_pinned("c1", True)  # 置顶较早创建的 c1
    rows = r.list_conversations("u1")
    assert rows[0]["id"] == "c1" and rows[0]["pinned"] == 1  # 置顶优先
    assert all("pinned" in c for c in rows)
    r.set_pinned("c1", False)
    assert {c["id"]: c["pinned"] for c in r.list_conversations("u1")}["c1"] == 0


def test_tenant_isolates_conversations_and_messages(tmp_path):
    r = SessionRepository(str(tmp_path / "tenant.db"))
    r.create_conversation("u1", "A", "biao", "same", tenant_id="tenant-a")
    r.create_conversation("u1", "B", "biao", "same", tenant_id="tenant-b")
    r.add_message("same", "user", "a-msg", tenant_id="tenant-a")
    r.add_message("same", "user", "b-msg", tenant_id="tenant-b")

    assert r.get_conversation("same", tenant_id="tenant-a")["title"] == "A"
    assert r.get_conversation("same", tenant_id="tenant-b")["title"] == "B"
    assert [m["content"] for m in r.list_messages("same", tenant_id="tenant-a")] == ["a-msg"]
    assert [m["content"] for m in r.list_messages("same", tenant_id="tenant-b")] == ["b-msg"]
    assert [c["title"] for c in r.list_conversations("u1", tenant_id="tenant-a")] == ["A"]

    r.delete_conversation("same", tenant_id="tenant-a")
    assert r.get_conversation("same", tenant_id="tenant-a") is None
    assert r.get_conversation("same", tenant_id="tenant-b")["title"] == "B"


def test_clear_conversation_history_preserves_task_and_clears_indexes(tmp_path):
    r = SessionRepository(str(tmp_path / "clear.db"))
    r.create_conversation("u1", "A", "biao", "same", tenant_id="tenant-a")
    r.create_conversation("u1", "B", "biao", "same", tenant_id="tenant-b")
    r.add_message("same", "user", "tenant-a uniquealpha", tenant_id="tenant-a")
    r.add_message("same", "assistant", "tenant-b uniquealpha", tenant_id="tenant-b")
    r.upsert_feedback("same", "ts-a", "up", tenant_id="tenant-a")
    r.upsert_feedback("same", "ts-b", "down", tenant_id="tenant-b")

    assert r.search_messages("u1", "uniquealpha", tenant_id="tenant-a")
    assert r.clear_conversation_history("same", tenant_id="tenant-a") == 1

    assert r.get_conversation("same", tenant_id="tenant-a")["title"] == "A"
    assert r.list_messages("same", tenant_id="tenant-a") == []
    assert r.list_feedback("same", tenant_id="tenant-a") == []
    assert r.search_messages("u1", "uniquealpha", tenant_id="tenant-a") == []
    assert [m["content"] for m in r.list_messages("same", tenant_id="tenant-b")] == ["tenant-b uniquealpha"]
    assert r.list_feedback("same", tenant_id="tenant-b")[0]["rating"] == "down"


def test_clear_conversation_history_endpoint_requires_owner(monkeypatch, tmp_path):
    sessions = SessionRepository(str(tmp_path / "api.db"))
    monkeypatch.setattr(main, "_SESSIONS", sessions)

    async def _fake_identity(request, fallback_user="demo-user"):
        return Identity(user_id="owner", channel_user_id="owner", roles=["viewer"], permissions=["*"])

    monkeypatch.setattr(main, "_identity", _fake_identity)
    tenant_id = str(main.CFG["yudao"].get("tenant_id") or "default")
    sessions.create_conversation("owner", "owned", "biao", "owned", tenant_id=tenant_id)
    sessions.add_message("owned", "user", "clear me", tenant_id=tenant_id)
    sessions.create_conversation("other", "other", "biao", "other", tenant_id=tenant_id)
    sessions.add_message("other", "user", "do not clear", tenant_id=tenant_id)

    client = TestClient(main.app)
    ok = client.delete("/v1/conversations/owned/messages")
    denied = client.delete("/v1/conversations/other/messages")

    assert ok.status_code == 200
    assert ok.json()["data"]["cleared"] == 1
    assert sessions.get_conversation("owned", tenant_id=tenant_id) is not None
    assert sessions.list_messages("owned", tenant_id=tenant_id) == []
    assert denied.status_code == 403
    assert [m["content"] for m in sessions.list_messages("other", tenant_id=tenant_id)] == ["do not clear"]
