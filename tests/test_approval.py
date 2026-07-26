import asyncio
import json
import sqlite3

import pytest

from app.persistence.approval_repo import (
    ApprovalIdempotencyConflict,
    ApprovalPreconditionFailed,
    ApprovalRepository,
    approval_resolution_hash,
)
from app.persistence.run_event_repo import RunEventRepository
from app.projects.yanchang.yanchang_tools import RecordPlanTool
from vango_harness.context import Identity, RunContext
from vango_harness.messages import Message, Role, ToolCall, ToolResult
from vango_harness.middleware.approval import ApprovalMiddleware
from vango_harness.middleware.audit import AuditMiddleware
from vango_harness.middleware.base import Pipeline
from vango_harness.models.base import ChatResponse
from vango_harness.run_events import SINK_STATE_KEY
from vango_harness.tools.base import ToolMetadata, ToolRegistry


def _ctx(tmp_path) -> RunContext:
    ctx = RunContext(run_id="run", request_id="req", trace_id="trace", thread_id="thread",
                     identity=Identity(user_id="u1"), project="yanchang")
    ctx.state[SINK_STATE_KEY] = RunEventRepository(str(tmp_path / "trace.db"))
    ctx.state["current_message"] = "明日上站计划:巴拉素混煤至华业开泰20000吨。"
    return ctx


class _ApprovalTool:
    name = "write_plan"
    description = "write"
    parameters = {"type": "object", "properties": {}}
    metadata = ToolMetadata(side_effect="write", requires_approval=True, risk_level="high", audit_level="high")

    def __init__(self):
        self.invoked = 0

    async def prepare_approval(self, args, ctx):
        return {
            "idempotency_key": "same-key",
            "preview": {"count": 1, "rows": [{"x": 1}]},
            "message": "pending",
        }

    async def invoke(self, args, ctx):
        self.invoked += 1
        return ToolResult(tool_call_id="", content="committed", meta={"intent": "write"})


def test_approval_middleware_creates_pending_without_invoking_tool(tmp_path):
    repo = ApprovalRepository(str(tmp_path / "approval.db"))
    tool = _ApprovalTool()
    reg = ToolRegistry()
    reg.register(tool)
    ctx = _ctx(tmp_path)
    pipeline = Pipeline([ApprovalMiddleware(repo, reg)])
    call = ToolCall(id="call-1", name="write_plan", arguments={"text": "x"})

    async def go():
        return await pipeline.run_tool(ctx, call, lambda: tool.invoke(call.arguments, ctx))

    result = asyncio.run(go())
    rows = ctx.state[SINK_STATE_KEY].list_by_run("default", ctx.run_id)

    assert tool.invoked == 0
    assert result.meta["approval_requested"] is True
    assert result.meta["approval_status"] == "pending"
    assert result.meta["preview"]["count"] == 1
    assert any(r["event_type"] == "approval_requested" for r in rows)


def test_approval_repository_idempotency_and_commit_state(tmp_path):
    repo = ApprovalRepository(str(tmp_path / "approval.db"))
    ctx = _ctx(tmp_path)
    call = ToolCall(id="call-1", name="write_plan", arguments={"text": "x"})

    first = repo.create_or_get(ctx, call, idempotency_key="same", draft={"preview": {"count": 1}})
    second = repo.create_or_get(ctx, call, idempotency_key="same", draft={"preview": {"count": 1}})
    with pytest.raises(ApprovalIdempotencyConflict):
        repo.create_or_get(ctx, ToolCall(id="call-2", name="write_plan", arguments={"text": "changed"}), idempotency_key="same", draft={"preview": {"count": 2}})
    with pytest.raises(ApprovalPreconditionFailed, match="maker and checker"):
        repo.begin_commit(
            "default",
            first["approval_id"],
            "u1",
            "reason",
            idempotency_key="resolve-1",
            request_hash=approval_resolution_hash(
                approval_id=first["approval_id"],
                decision="approve",
                reason="reason",
                ticket="CHG-1",
                expected_version=first["resource_version"],
            ),
            expected_version=first["resource_version"],
            ticket="CHG-1",
        )
    resolve_hash = approval_resolution_hash(
        approval_id=first["approval_id"],
        decision="approve",
        reason="reason",
        ticket="CHG-1",
        expected_version=first["resource_version"],
    )
    committing = repo.begin_commit(
        "default",
        first["approval_id"],
        "u2",
        "reason",
        idempotency_key="resolve-1",
        request_hash=resolve_hash,
        expected_version=first["resource_version"],
        ticket="CHG-1",
    )
    committed = repo.mark_committed("default", first["approval_id"], {"count": 1})
    replay = repo.begin_commit(
        "default",
        first["approval_id"],
        "u2",
        "reason",
        idempotency_key="resolve-1",
        request_hash=resolve_hash,
        expected_version=first["resource_version"],
        ticket="CHG-1",
    )

    assert first["approval_id"] == second["approval_id"]
    assert first["args"]["raw_recorded"] is False
    assert first["draft"]["raw_draft_recorded"] is False
    assert committing["content_loaded"] is True
    assert committing["draft"]["preview"]["count"] == 1
    assert committing["status"] == "committing"
    assert committed["status"] == "committed"
    assert committed["public_result"]["count"] == 1
    assert committed["result"]["raw_recorded"] is False
    assert replay["status"] == "committed"
    assert replay["public_result"]["count"] == 1


def test_approval_reject_requires_ticket_version_and_idempotency(tmp_path):
    repo = ApprovalRepository(str(tmp_path / "approval.db"))
    ctx = _ctx(tmp_path)
    first = repo.create_or_get(
        ctx,
        ToolCall(id="call-1", name="write_plan", arguments={"text": "x"}),
        idempotency_key="same",
        draft={"preview": {"count": 1}},
    )
    with pytest.raises(ApprovalPreconditionFailed, match="Idempotency-Key"):
        repo.reject("default", first["approval_id"], "u2", "reject reason")
    with pytest.raises(ApprovalPreconditionFailed, match="ticket"):
        repo.reject(
            "default",
            first["approval_id"],
            "u2",
            "reject reason",
            idempotency_key="reject-1",
            request_hash=approval_resolution_hash(
                approval_id=first["approval_id"],
                decision="reject",
                reason="reject reason",
                ticket="",
                expected_version=first["resource_version"],
            ),
            expected_version=first["resource_version"],
            ticket="",
        )
    with pytest.raises(ApprovalPreconditionFailed, match="expected_version"):
        repo.reject(
            "default",
            first["approval_id"],
            "u2",
            "reject reason",
            idempotency_key="reject-1",
            request_hash=approval_resolution_hash(
                approval_id=first["approval_id"],
                decision="reject",
                reason="reject reason",
                ticket="CHG-1",
                expected_version="0",
            ),
            expected_version="0",
            ticket="CHG-1",
        )


def test_legacy_approval_without_p04_metadata_is_quarantined(tmp_path):
    db = str(tmp_path / "approval.db")
    repo = ApprovalRepository(db)
    conn = sqlite3.connect(db)
    conn.execute(
        """
        insert into approval_requests(
          approval_id,tenant_id,run_id,user_id,project,tool_name,status,idempotency_key,
          args_json,draft_json,created_at,updated_at
        ) values(?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            "legacy-1",
            "default",
            "run",
            "u1",
            "yanchang",
            "write_plan",
            "pending",
            "legacy-key",
            json.dumps({"text": "raw"}),
            json.dumps({"preview": {"count": 1}}),
            "2026-07-12T00:00:00",
            "2026-07-12T00:00:00",
        ),
    )
    conn.commit()
    conn.close()

    with pytest.raises(ApprovalPreconditionFailed, match="quarantined"):
        repo.begin_commit(
            "default",
            "legacy-1",
            "u2",
            "reason",
            idempotency_key="resolve-legacy",
            request_hash=approval_resolution_hash(
                approval_id="legacy-1",
                decision="approve",
                reason="reason",
                ticket="CHG-1",
                expected_version="1",
            ),
            expected_version="1",
            ticket="CHG-1",
        )


class _FakeModel:
    async def complete(self, req):
        payload = {
            "plan_type": "DAILY",
            "plan_type_raw": "明日上站计划",
            "plan_date": "2026-07-01",
            "plan_month": None,
            "lines": [
                {
                    "source": "巴拉素",
                    "coal": "混煤",
                    "dest": "华业开泰",
                    "quantity_ton": 20000,
                    "raw_line": "巴拉素混煤至华业开泰20000吨",
                }
            ],
        }
        return ChatResponse(message=Message(role=Role.ASSISTANT, content=json.dumps(payload, ensure_ascii=False)))


class _FakeDB:
    def __init__(self):
        self.ops = []

    def execute_txn(self, ops):
        self.ops = ops
        return []


def test_yc_record_plan_prepares_draft_then_commits_after_approval(monkeypatch, tmp_path):
    monkeypatch.setattr("app.projects.yanchang.yanchang_tools.get_model", lambda name: _FakeModel())
    db = _FakeDB()
    tool = RecordPlanTool(db, "fake")
    ctx = _ctx(tmp_path)
    text = ctx.state["current_message"]

    draft = asyncio.run(tool.prepare_approval({"text": text}, ctx))
    assert db.ops == []
    assert draft["preview"]["count"] == 1
    assert draft["preview"]["rows"][0]["source_name"] == "巴拉素煤矿"

    result = asyncio.run(tool.commit_approval({"approval_id": "a1", "tool_call_id": "c1", "draft": draft}, ctx))

    assert not result.is_error
    assert result.meta["intent"] == "record_plan"
    assert result.meta["approval_status"] == "committed"
    assert len(db.ops) == 2


def test_audit_records_pending_approvals(tmp_path):
    from app.persistence.sqlite_repo import SqliteRepository

    db = str(tmp_path / "audit.db")
    mw = AuditMiddleware(SqliteRepository(db))
    ctx = _ctx(tmp_path)
    ctx.state["pending_approvals"] = [{"approval_id": "a1", "tool_name": "write_plan"}]

    asyncio.run(mw.after_agent(ctx, [Message(role=Role.ASSISTANT, content="pending")]))

    import sqlite3

    conn = sqlite3.connect(db)
    body = conn.execute("select body from audit order by id desc limit 1").fetchone()[0]
    conn.close()
    fields = json.loads(body)
    assert fields["pending_approvals"][0]["approval_id"] == "a1"
