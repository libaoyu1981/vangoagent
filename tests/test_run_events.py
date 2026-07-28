import asyncio
import hashlib
import json
import sqlite3

import pytest

from app.persistence.run_event_repo import RunEventRepository
from app.persistence.sqlite_repo import SqliteRepository
from app.workspaces.state_scope import (
    RUN_EVENT_HASH_VERSION_V2,
    WORKSPACE_BINDING_REQUIRED,
    WORKSPACE_STATE_INTEGRITY_ERROR,
    WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
    WorkspaceStateError,
)
from vango_harness.context import (
    Identity,
    RunContext,
    TenantContext,
    _trusted_workspace_run_binding,
)
from vango_harness.loop import AgentLoop
from vango_harness.messages import Message, Role, ToolResult
from vango_harness.middleware.audit import AuditMiddleware
from vango_harness.middleware.base import Pipeline
from vango_harness.middleware.model_observability import ModelObservabilityMiddleware
from vango_harness.models.base import ChatChunk, ToolCallDelta
from vango_harness.run_events import SINK_STATE_KEY
from vango_harness.tools.base import ToolRegistry


def _ctx(tmp_path, run_id="run") -> RunContext:
    repo = RunEventRepository(str(tmp_path / "trace.db"))
    ctx = RunContext(
        run_id=run_id,
        request_id="req",
        trace_id="trace",
        thread_id="thread",
        identity=Identity(user_id="u1"),
        project="biao",
    )
    ctx.state[SINK_STATE_KEY] = repo
    ctx.state["current_message"] = "hi"
    return ctx


def _bound_ctx(*, run_id: str = "run-bound", workspace_id: str = "workspace-a") -> RunContext:
    binding = _trusted_workspace_run_binding(
        installation_scope_id="install-01",
        tenant_id="tenant-a",
        workspace_id=workspace_id,
        project_id="crm",
        profile_key="crm",
        agent_instance_id=f"agent-{workspace_id}",
    )
    return RunContext(
        run_id=run_id,
        request_id="req-bound",
        trace_id="trace-bound",
        thread_id="thread-bound",
        tenant_id="tenant-a",
        tenant=TenantContext(tenant_id="tenant-a", source="authenticated"),
        identity=Identity(user_id="user-a"),
        project="crm",
        workspace_binding=binding,
        state={"agent_profile": "crm"},
    )


def test_repository_appends_seq_and_reads_by_run(tmp_path):
    db = str(tmp_path / "trace.db")
    repo = RunEventRepository(db)
    RunEventRepository(db)  # idempotent migration
    ctx = RunContext(
        run_id="r",
        request_id="req",
        trace_id="tr",
        thread_id="th",
        identity=Identity(user_id="u"),
        project="biao",
    )

    first = repo.append(ctx, "run_started", {"x": 1})
    second = repo.append(ctx, "final", {"content": "ok"})
    rows = repo.list_by_run("default", "r")

    assert [first["seq"], second["seq"]] == [1, 2]
    assert [r["seq"] for r in rows] == [1, 2]
    assert rows[0]["payload"] == {"x": 1}
    assert rows[0]["hash"]

    conn = sqlite3.connect(db)
    version = conn.execute("select max(version) from run_event_schema_meta").fetchone()[0]
    conn.close()
    assert version >= 1


def test_run_event_strict_append_requires_binding_before_sql(tmp_path):
    db_path = tmp_path / "trace.db"
    repo = RunEventRepository(str(db_path), require_workspace_binding=True)
    ctx = RunContext(
        run_id="r",
        thread_id="th",
        identity=Identity(user_id="u"),
        project="crm",
    )

    with pytest.raises(WorkspaceStateError) as caught:
        repo.append(ctx, "run_started", {"secret": "payload"})

    assert caught.value.code == WORKSPACE_BINDING_REQUIRED
    with sqlite3.connect(db_path) as connection:
        assert connection.execute("select count(*) from run_events").fetchone()[0] == 0


def test_run_event_bound_v2_hash_body_scope_and_v1_invisibility(tmp_path):
    db_path = tmp_path / "trace-v2.db"
    repo = RunEventRepository(str(db_path))
    ctx = _bound_ctx()

    event = repo.append(ctx, "run_started", {"content": "visible"})

    assert event["hash_version"] == RUN_EVENT_HASH_VERSION_V2
    assert event["workspace_id"] == "workspace-a"
    assert event["profile_key"] == "crm"
    assert event["agent_instance_id"] == "agent-workspace-a"
    assert event["hash_body"]
    assert hashlib.sha256(event["hash_body"].encode("utf-8")).hexdigest() == event["hash"]
    assert repo.list_by_run("tenant-a", "run-bound") == []
    rows = repo.list_by_run("tenant-a", "run-bound", authority=ctx.require_workspace_binding())
    assert [row["event_type"] for row in rows] == ["run_started"]
    assert rows[0]["payload"] == {"content": "visible"}


def test_run_event_insert_event_rejects_missing_or_mismatched_v2_materialization(tmp_path):
    repo = RunEventRepository(str(tmp_path / "trace-insert-v2.db"))
    event = repo.append(_bound_ctx(), "run_started", {"content": "visible"})
    missing = dict(event)
    missing.pop("hash_body")

    with pytest.raises(WorkspaceStateError) as caught:
        repo.insert_event(missing)
    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR

    mismatched = dict(event)
    mismatched["workspace_id"] = "workspace-other"
    with pytest.raises(WorkspaceStateError) as mismatch:
        repo.insert_event(mismatched)
    assert mismatch.value.code == WORKSPACE_STATE_INTEGRITY_ERROR


def test_run_event_v2_hash_body_tamper_is_rejected_on_read(tmp_path):
    db_path = tmp_path / "trace-tamper.db"
    repo = RunEventRepository(str(db_path))
    ctx = _bound_ctx()
    event = repo.append(ctx, "run_started", {"content": "visible"})
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "update run_events set hash_body=? where event_id=?",
            (event["hash_body"].replace("visible", "hidden"), event["event_id"]),
        )

    with pytest.raises(WorkspaceStateError) as caught:
        repo.list_by_run("tenant-a", "run-bound", authority=ctx.require_workspace_binding())
    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR


def test_run_event_wrong_workspace_list_does_not_select_payload(tmp_path, monkeypatch):
    repo = RunEventRepository(str(tmp_path / "trace-wrong-scope.db"))
    ctx_a = _bound_ctx(workspace_id="workspace-a")
    ctx_b = _bound_ctx(workspace_id="workspace-b")
    repo.append(ctx_a, "run_started", {"secret": "payload"})
    queries: list[str] = []
    original_conn = repo._conn

    def traced_conn():
        connection = original_conn()
        connection.set_trace_callback(queries.append)
        return connection

    monkeypatch.setattr(repo, "_conn", traced_conn)

    assert repo.list_by_run("tenant-a", "run-bound", authority=ctx_b.require_workspace_binding()) == []
    assert not any("payload_json" in query.lower() for query in queries)


def test_run_event_reopen_rejects_same_name_fake_v4_trigger(tmp_path):
    db_path = tmp_path / "trace-fake-trigger.db"
    RunEventRepository(str(db_path))
    with sqlite3.connect(db_path) as connection:
        connection.executescript(
            """
            drop trigger trg_run_events_ws_shape_v2_insert;
            create trigger trg_run_events_ws_shape_v2_insert
            before insert on run_events begin
              select 1;
            end;
            """
        )

    with pytest.raises(WorkspaceStateError) as caught:
        RunEventRepository(str(db_path))

    assert caught.value.code == WORKSPACE_STATE_SCHEMA_NOT_EXPANDED


def test_repository_coexists_with_audit_schema_meta(tmp_path):
    db = str(tmp_path / "audit-and-trace.db")
    SqliteRepository(db)
    repo = RunEventRepository(db)
    ctx = RunContext(run_id="r", thread_id="th", identity=Identity(user_id="u"), project="biao")

    repo.append(ctx, "run_started", {})
    SqliteRepository(db)  # audit migrations still idempotent after run_events init

    assert repo.list_by_run("default", "r")[0]["event_type"] == "run_started"


def test_repository_isolates_same_run_id_by_tenant(tmp_path):
    repo = RunEventRepository(str(tmp_path / "trace.db"))
    for tenant_id, content in (("tenant-a", "A"), ("tenant-b", "B")):
        ctx = RunContext(
            run_id="same-run",
            thread_id="th",
            tenant_id=tenant_id,
            identity=Identity(user_id="u"),
            project="biao",
        )
        repo.append(ctx, "final", {"content": content})

    assert repo.list_by_run("tenant-a", "same-run")[0]["payload"]["content"] == "A"
    assert repo.list_by_run("tenant-b", "same-run")[0]["payload"]["content"] == "B"
    assert repo.list_by_run("tenant-c", "same-run") == []


def test_repository_reads_thread_events_in_append_order(tmp_path):
    repo = RunEventRepository(str(tmp_path / "trace.db"))
    for run_id in ("run-a", "run-b"):
        ctx = RunContext(run_id=run_id, thread_id="thread", identity=Identity(user_id="u"), project="biao")
        repo.append(ctx, "run_started", {"run": run_id})
        repo.append(ctx, "final", {"run": run_id})

    rows = repo.list_by_thread("default", "thread")

    assert [(r["run_id"], r["event_type"]) for r in rows] == [
        ("run-a", "run_started"),
        ("run-a", "final"),
        ("run-b", "run_started"),
        ("run-b", "final"),
    ]


def test_repository_thread_event_limit_covers_long_skill_runs(tmp_path):
    repo = RunEventRepository(str(tmp_path / "trace.db"))
    ctx = RunContext(run_id="long-run", thread_id="thread", identity=Identity(user_id="u"), project="baixingle")
    for i in range(2500):
        repo.append(ctx, "budget_consumed", {"i": i})
    repo.append(ctx, "final", {"active_skill": "zl-warning-task"})

    rows = repo.list_by_thread("default", "thread", limit=5000)

    assert len(rows) == 2501
    assert rows[-1]["event_type"] == "final"
    assert rows[-1]["payload"]["active_skill"] == "zl-warning-task"


class _TextModel:
    name = "fake"

    async def stream(self, req):
        yield ChatChunk(delta_content="hello", finish_reason="stop")


def test_loop_records_streaming_events(tmp_path):
    ctx = _ctx(tmp_path)
    loop = AgentLoop(_TextModel(), Pipeline([]), registry=None)

    events = asyncio.run(_collect(loop, ctx))
    rows = ctx.state[SINK_STATE_KEY].list_by_run("default", ctx.run_id)

    assert [r["event_type"] for r in rows] == ["run_started", "model_request", "model_chunk", "final"]
    assert rows[2]["payload"]["mode"] == "summary"
    assert rows[2]["payload"]["token_chunks"] == 1
    assert rows[2]["payload"]["token_chars"] == 5
    assert rows[-1]["payload"]["answer_hash"] == hashlib.sha256("hello".encode("utf-8")).hexdigest()
    token = next(e for e in events if e.type == "token")
    assert token.data["run_id"] == ctx.run_id
    assert token.data["event_type"] == "model_chunk"
    assert "seq" not in token.data


class _UsageModel:
    name = "usage-model"

    async def stream(self, req):
        yield ChatChunk(delta_content="hello", finish_reason="stop")
        yield ChatChunk(usage={"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3})


def test_model_observability_records_streaming_usage_and_latency(tmp_path):
    ctx = _ctx(tmp_path)
    loop = AgentLoop(_UsageModel(), Pipeline([ModelObservabilityMiddleware()]), registry=None)

    asyncio.run(_collect(loop, ctx))
    rows = ctx.state[SINK_STATE_KEY].list_by_run("default", ctx.run_id)
    by_type = {r["event_type"]: r for r in rows}

    assert "model_call_started" in by_type
    finished = by_type["model_call_finished"]
    assert finished["payload"]["model"] == "usage-model"
    assert finished["payload"]["step"] == 0
    assert finished["payload"]["finish_reason"] == "stop"
    assert finished["payload"]["usage"] == {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3}
    assert finished["payload"]["duration_ms"] >= 0
    assert finished["payload"]["chunk_count"] == 2
    assert finished["payload"]["content_chars"] == 5


def test_model_observability_records_streaming_error(tmp_path):
    ctx = _ctx(tmp_path)
    loop = AgentLoop(_BoomModel(), Pipeline([ModelObservabilityMiddleware()]), registry=None)

    with pytest.raises(RuntimeError):
        asyncio.run(_collect(loop, ctx))
    rows = ctx.state[SINK_STATE_KEY].list_by_run("default", ctx.run_id)
    types = [r["event_type"] for r in rows]

    assert "model_call_error" in types
    assert types[-1] == "error"
    model_error = next(r for r in rows if r["event_type"] == "model_call_error")
    assert model_error["payload"]["error_type"] == "RuntimeError"
    assert model_error["payload"]["chunk_count"] == 0


class _OneToolModel:
    name = "fake"

    def __init__(self):
        self.turn = 0

    async def stream(self, req):
        self.turn += 1
        if self.turn == 1:
            yield ChatChunk(
                tool_call_deltas=[
                    ToolCallDelta(index=0, id="call-1", name="ping", arguments=json.dumps({"q": "x"}))
                ],
                finish_reason="tool_calls",
            )
            return
        yield ChatChunk(delta_content="done", finish_reason="stop")


class _PingTool:
    name = "ping"
    description = "test tool"
    parameters = {"type": "object", "properties": {}}

    async def invoke(self, args, ctx):
        return ToolResult(tool_call_id="call-1", content="evidence", meta={"sql": "select 1"})


def test_loop_records_tool_events(tmp_path):
    ctx = _ctx(tmp_path)
    reg = ToolRegistry()
    reg.register(_PingTool())
    loop = AgentLoop(_OneToolModel(), Pipeline([]), registry=reg, max_steps=4)

    asyncio.run(_collect(loop, ctx))
    rows = ctx.state[SINK_STATE_KEY].list_by_run("default", ctx.run_id)
    types = [r["event_type"] for r in rows]

    assert "tool_call_requested" in types
    assert "tool_started" in types
    assert "tool_finished" in types
    finished = next(r for r in rows if r["event_type"] == "tool_finished")
    assert finished["payload"]["tool_call_id"] == "call-1"
    assert finished["payload"]["meta"]["sql"] == "select 1"


class _BoomModel:
    name = "boom"

    async def stream(self, req):
        raise RuntimeError("model down")
        yield  # pragma: no cover


def test_loop_records_error_event(tmp_path):
    ctx = _ctx(tmp_path)
    loop = AgentLoop(_BoomModel(), Pipeline([]), registry=None)

    with pytest.raises(RuntimeError):
        asyncio.run(_collect(loop, ctx))
    rows = ctx.state[SINK_STATE_KEY].list_by_run("default", ctx.run_id)

    assert rows[-1]["event_type"] == "error"
    assert rows[-1]["payload"]["error_type"] == "RuntimeError"


def test_audit_records_answer_hash(tmp_path):
    db = str(tmp_path / "audit.db")
    mw = AuditMiddleware(SqliteRepository(db))
    ctx = RunContext(run_id="r", thread_id="t", identity=Identity(user_id="u"), project="biao")

    asyncio.run(mw.after_agent(ctx, [Message(role=Role.ASSISTANT, content="answer")]))

    conn = sqlite3.connect(db)
    body = conn.execute("select body from audit order by id desc limit 1").fetchone()[0]
    conn.close()
    fields = json.loads(body)
    assert fields["answer_hash"] == hashlib.sha256("answer".encode("utf-8")).hexdigest()


async def _collect(loop, ctx):
    return [ev async for ev in loop.run(ctx, [Message(role=Role.USER, content="hi")])]
