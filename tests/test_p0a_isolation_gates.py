from __future__ import annotations

import json

from app.persistence.memory_repo import MemoryRepository
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.session_repo import SessionRepository
from app.persistence.sqlite_repo import SqliteRepository
from vango_harness.context import Identity, RunContext


def test_p0a_tenant_ab_sessions_memory_run_events_and_audit_are_isolated(tmp_path):
    sessions = SessionRepository(str(tmp_path / "sessions.db"))
    memory = MemoryRepository(str(tmp_path / "memory.db"))
    run_events = RunEventRepository(str(tmp_path / "events.db"))
    audit = SqliteRepository(str(tmp_path / "audit.db"))

    for tenant, marker in (("tenant-a", "A"), ("tenant-b", "B")):
        sessions.create_conversation("u", marker, "biao", "same-conv", tenant_id=tenant)
        sessions.add_message("same-conv", "user", f"{marker}-message", tenant_id=tenant)
        memory.add("u", "biao", "user", "same-name", f"{marker}-memory", [1.0, 0.0], tenant_id=tenant)
        ctx = RunContext(run_id="same-run", thread_id="same-conv", tenant_id=tenant, identity=Identity(user_id="u"), project="biao")
        run_events.append(ctx, "final", {"marker": marker})
        fields = {
            "tenant_id": tenant,
            "run_id": "same-run",
            "thread_id": "same-conv",
            "user": "u",
            "project": "biao",
            "authz_shadow_mismatches": [{"tool": f"tool-{marker}", "legacy_allowed": True}],
        }
        audit.append_audit_chained(fields, json.dumps(fields, sort_keys=True))

    assert sessions.get_conversation("same-conv", tenant_id="tenant-a")["title"] == "A"
    assert sessions.get_conversation("same-conv", tenant_id="tenant-b")["title"] == "B"
    assert [m["content"] for m in sessions.list_messages("same-conv", tenant_id="tenant-a")] == ["A-message"]
    assert [m["content"] for m in sessions.list_messages("same-conv", tenant_id="tenant-b")] == ["B-message"]

    assert memory.list_memories("u", "biao", tenant_id="tenant-a")[0]["content"] == "A-memory"
    assert memory.list_memories("u", "biao", tenant_id="tenant-b")[0]["content"] == "B-memory"
    assert memory.search("u", "biao", [1.0, 0.0], tenant_id="tenant-a")[0]["content"] == "A-memory"
    assert memory.search("u", "biao", [1.0, 0.0], tenant_id="tenant-b")[0]["content"] == "B-memory"

    assert run_events.list_by_run("tenant-a", "same-run")[0]["payload"]["marker"] == "A"
    assert run_events.list_by_run("tenant-b", "same-run")[0]["payload"]["marker"] == "B"
    assert run_events.list_by_run("tenant-c", "same-run") == []

    assert audit.list_authz_shadow_mismatches(tenant_id="tenant-a")[0]["tool"] == "tool-A"
    assert audit.list_authz_shadow_mismatches(tenant_id="tenant-b")[0]["tool"] == "tool-B"
