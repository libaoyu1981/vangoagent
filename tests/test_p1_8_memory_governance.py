from __future__ import annotations

import asyncio
import json
import sqlite3

from fastapi.testclient import TestClient

import app.gateway.main as main
from app.memory.middleware import MemoryMiddleware
from app.persistence.memory_repo import MemoryRepository
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.session_repo import SessionRepository
from app.persistence.sqlite_repo import SqliteRepository
from app.workspaces.state_scope import _trusted_workspace_state_authority
from vango_harness.context import (
    Identity,
    RunContext,
    TenantContext,
    _trusted_workspace_run_binding,
)
from vango_harness.run_events import SINK_STATE_KEY


class _FakeEmb:
    async def embed(self, texts):
        return [[1.0 if "alpha" in text else 0.0, 1.0 if "beta" in text else 0.0] for text in texts]


def _ctx(tmp_path, *, tenant_id="tenant-a", profile_key="biao", user_id="u1") -> RunContext:
    ctx = RunContext(
        run_id="run-memory",
        trace_id="trace-memory",
        request_id="req-memory",
        thread_id="cid-memory",
        tenant_id=tenant_id,
        tenant=TenantContext(tenant_id=tenant_id, source="test"),
        identity=Identity(user_id=user_id, attrs={"tenant_id": tenant_id}),
        project="biao",
    )
    ctx.state["current_message"] = "alpha preference lookup"
    ctx.state["profile_key"] = profile_key
    ctx.state["agent_profile"] = profile_key
    ctx.state[SINK_STATE_KEY] = RunEventRepository(str(tmp_path / "events.db"))
    return ctx


def _ident(roles=("admin",), tenant_id="tenant-a"):
    return Identity(
        user_id="admin-a",
        channel_user_id="admin-a",
        roles=list(roles),
        permissions=["*"] if "admin" in roles else [],
        attrs={"tenant_id": tenant_id, "tenant_source": "test"},
    )


def _patch_identity(monkeypatch, ident):
    async def _fake(request, fallback_user="demo-user"):
        return ident

    monkeypatch.setattr(main, "_identity", _fake)


def _authority():
    binding = _trusted_workspace_run_binding(
        installation_scope_id="install-01",
        tenant_id="tenant-a",
        workspace_id="workspace-a",
        project_id="biao",
        profile_key="biao",
        agent_instance_id="agent-biao",
    )
    return _trusted_workspace_state_authority(
        binding=binding,
        workspace_version=7,
        agent_instance_version=11,
        agent_enabled=True,
    )


class _StrictMemoryProbe:
    require_workspace_binding = True

    def __init__(self) -> None:
        self.authorities: list[object] = []

    def _record(self, authority: object | None) -> None:
        assert authority is not None
        self.authorities.append(authority)

    def expire_due_rows(self, *, tenant_id: str, authority=None):
        del tenant_id
        self._record(authority)
        return []

    def count(self, *_args, authority=None, **_kwargs):
        self._record(authority)
        return 1

    def search(self, *_args, authority=None, **_kwargs):
        self._record(authority)
        return [
            {
                "id": 1,
                "type": "user",
                "name": "alpha",
                "content": "alpha memory",
                "score": 1.0,
                "status": "approved",
                "sensitivity": "internal",
                "profile_key": "biao",
                "threat_scan": {},
            }
        ]

    def mark_recalled(self, *_args, authority=None, **_kwargs):
        self._record(authority)
        return 1


def test_memory_middleware_passes_authority_in_strict_mode(tmp_path):
    authority = _authority()
    repo = _StrictMemoryProbe()
    ctx = _ctx(tmp_path, profile_key="biao")
    object.__setattr__(ctx, "workspace_binding", authority.binding)
    ctx.state["workspace_state_authority"] = authority

    asyncio.run(MemoryMiddleware(repo, _FakeEmb()).before_agent(ctx, []))

    assert repo.authorities
    assert all(item is authority for item in repo.authorities)


def test_pending_memory_is_not_injected_until_approved_and_trace_is_sanitized(tmp_path):
    repo = MemoryRepository(str(tmp_path / "memory.db"))
    repo.propose(
        "u1",
        "biao",
        "user",
        "alpha",
        "alpha approved after review",
        [1.0, 0.0],
        tenant_id="tenant-a",
        profile_key="biao",
        source_run_id="source-run",
    )
    ctx = _ctx(tmp_path)

    asyncio.run(MemoryMiddleware(repo, _FakeEmb()).before_agent(ctx, []))

    assert "memory_block" not in ctx.state
    rows = ctx.state[SINK_STATE_KEY].list_by_run("tenant-a", "run-memory")
    assert rows[-1]["event_type"] == "memory_recall"
    assert rows[-1]["payload"]["decision"] == "skipped_no_active_memory"

    mem_id = repo.review_queue("tenant-a")[0]["id"]
    assert repo.approve("u1", mem_id, tenant_id="tenant-a", actor="admin-a", reason="valid")

    asyncio.run(MemoryMiddleware(repo, _FakeEmb()).before_agent(ctx, []))

    assert "alpha approved after review" in ctx.state["memory_block"]
    rows = ctx.state[SINK_STATE_KEY].list_by_run("tenant-a", "run-memory")
    injected = [row for row in rows if row["event_type"] == "memory_recall"][-1]
    payload = json.dumps(injected["payload"], ensure_ascii=False)
    assert injected["payload"]["decision"] == "injected"
    assert injected["payload"]["memory_ids"] == [mem_id]
    assert "alpha approved after review" not in payload
    assert injected["payload"]["content_included"] is False


def test_memory_ttl_profile_scope_and_soft_delete(tmp_path):
    repo = MemoryRepository(str(tmp_path / "memory.db"))
    expired_id = repo.add(
        "u1",
        "biao",
        "user",
        "expired",
        "alpha expired",
        [1.0, 0.0],
        tenant_id="tenant-a",
        profile_key="biao",
        ttl_days=0,
    )
    other_profile_id = repo.add(
        "u1",
        "biao",
        "user",
        "other-profile",
        "alpha other profile",
        [1.0, 0.0],
        tenant_id="tenant-a",
        profile_key="other",
    )
    active_id = repo.add(
        "u1",
        "biao",
        "user",
        "active",
        "alpha active",
        [1.0, 0.0],
        tenant_id="tenant-a",
        profile_key="biao",
    )

    assert repo.expire_due("tenant-a") >= 1
    hits = repo.search("u1", "biao", [1.0, 0.0], tenant_id="tenant-a", query_text="alpha", profile_key="biao")

    assert [row["id"] for row in hits] == [active_id]
    assert expired_id not in [row["id"] for row in hits]
    assert other_profile_id not in [row["id"] for row in hits]

    assert repo.delete("u1", active_id, tenant_id="tenant-a", actor="u1")
    assert repo.count("u1", "biao", tenant_id="tenant-a", profile_key="biao") == 0
    deleted = repo.list_memories("u1", "biao", tenant_id="tenant-a", include_deleted=True)
    assert any(row["id"] == active_id and row["status"] == "deleted" for row in deleted)


def test_session_search_is_user_tenant_project_scoped(tmp_path):
    sessions = SessionRepository(str(tmp_path / "sessions.db"))
    sessions.create_conversation("u1", "alpha", "biao", "cid-a", tenant_id="tenant-a")
    sessions.create_conversation("u2", "alpha", "biao", "cid-b", tenant_id="tenant-a")
    sessions.create_conversation("u1", "alpha", "other", "cid-c", tenant_id="tenant-a")
    sessions.add_message("cid-a", "user", "alpha tenant a visible", tenant_id="tenant-a")
    sessions.add_message("cid-b", "user", "alpha other user", tenant_id="tenant-a")
    sessions.add_message("cid-c", "user", "alpha other project", tenant_id="tenant-a")

    rows = sessions.search_messages("u1", "alpha", project="biao", tenant_id="tenant-a")

    assert [row["conversation_id"] for row in rows] == ["cid-a"]


def test_gateway_memory_review_delete_export_and_audit(monkeypatch, tmp_path):
    db = str(tmp_path / "control.db")
    memory = MemoryRepository(str(tmp_path / "memory.db"))
    events = RunEventRepository(db)
    monkeypatch.setattr(main, "_MEMORY", memory)
    monkeypatch.setattr(main, "_RUN_EVENTS", events)
    monkeypatch.setattr(main, "_REPO", SqliteRepository(db))
    monkeypatch.setattr(main, "_SESSIONS", SessionRepository(str(tmp_path / "sessions.db")))
    _patch_identity(monkeypatch, _ident())
    client = TestClient(main.app)

    created = client.post(
        "/v1/memories",
        params={"profile_key": "biao"},
        json={"content": "alpha pending memory", "name": "alpha", "status": "pending_review", "sensitivity": "sensitive"},
    )

    assert created.status_code == 200
    assert created.json()["status"] == "pending_review"
    pending = client.get("/v1/admin/memories/review", params={"project": "biao"})
    assert pending.status_code == 200
    mem_id = pending.json()["data"][0]["id"]

    approved = client.post(f"/v1/admin/memories/{mem_id}/approve", params={"user_id": "admin-a"}, json={"reason": "ok"})
    assert approved.status_code == 200
    assert approved.json()["ok"] is True

    listed = client.get("/v1/memories", params={"profile_key": "biao", "q": "alpha"})
    assert listed.status_code == 200
    assert listed.json()["data"][0]["status"] == "approved"
    assert listed.json()["policy"]["automatic_memory_committed_without_approval"] is False

    exported = client.get("/v1/memories/export", params={"profile_key": "biao"})
    assert exported.status_code == 200
    assert exported.json()["data"]["memory_count"] == 1

    deleted = client.delete(f"/v1/memories/{mem_id}")
    assert deleted.status_code == 200
    assert deleted.json()["ok"] is True

    conn = sqlite3.connect(db)
    bodies = [row[0] for row in conn.execute("select body from audit order by id").fetchall()]
    conn.close()
    rendered = "\n".join(bodies)
    assert "memory_candidate_proposed" in rendered
    assert "memory_approved" in rendered
    assert "memory_exported" in rendered
    assert "memory_deleted" in rendered
    assert "alpha pending memory" not in rendered
