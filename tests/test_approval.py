import asyncio
import json
import sqlite3
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from app.gateway import main
from app.persistence.approval_repo import (
    ApprovalIdempotencyConflict,
    ApprovalPreconditionFailed,
    ApprovalRepository,
    approval_resolution_hash,
)
from app.persistence.run_event_repo import RunEventRepository
from app.workspaces.state_scope import (
    WORKSPACE_BINDING_REQUIRED,
    WORKSPACE_STATE_INTEGRITY_ERROR,
    WORKSPACE_STATE_LEGACY_UNIQUE_CONFLICT,
    WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
    WorkspaceStateError,
    require_workspace_state_authority,
    _trusted_workspace_state_authority,
)
from app.projects.yanchang.yanchang_tools import RecordPlanTool
from vango_harness.context import (
    Identity,
    RunContext,
    TenantContext,
    _trusted_workspace_run_binding,
)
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


def _bound_ctx(tmp_path, *, workspace_id: str = "workspace-a") -> RunContext:
    binding = _trusted_workspace_run_binding(
        installation_scope_id="install-01",
        tenant_id="tenant-a",
        workspace_id=workspace_id,
        project_id="crm",
        profile_key="crm",
        agent_instance_id=f"agent-{workspace_id}",
    )
    ctx = RunContext(
        run_id="run-bound",
        request_id="req-bound",
        trace_id="trace-bound",
        thread_id="thread-bound",
        tenant_id="tenant-a",
        tenant=TenantContext(tenant_id="tenant-a", source="authenticated"),
        identity=Identity(user_id="maker-a"),
        project="crm",
        workspace_binding=binding,
        state={"agent_profile": "crm"},
    )
    ctx.state[SINK_STATE_KEY] = RunEventRepository(str(tmp_path / f"trace-{workspace_id}.db"))
    ctx.state["current_message"] = "approval workspace scoped"
    return ctx


def _bound_authority(*, workspace_id: str = "workspace-a"):
    binding = _trusted_workspace_run_binding(
        installation_scope_id="install-01",
        tenant_id="tenant-a",
        workspace_id=workspace_id,
        project_id="crm",
        profile_key="crm",
        agent_instance_id=f"agent-{workspace_id}",
    )
    return _trusted_workspace_state_authority(
        binding=binding,
        workspace_version=1,
        agent_instance_version=1,
        agent_enabled=True,
    )


def _call(name: str = "write_plan") -> ToolCall:
    return ToolCall(id="call-1", name=name, arguments={"text": "x"})


def _resolve_hash_v2(row: dict, *, decision: str = "approve", idempotency_key: str = "resolve-1") -> str:
    return ApprovalRepository.approval_resolution_hash_v2(
        row,
        decision=decision,
        reason="reason",
        ticket="CHG-1",
        expected_version=row["resource_version"],
        idempotency_key=idempotency_key,
    )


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

    async def commit_approval(self, approval: dict, ctx: RunContext):
        self.invoked += 1
        self.last_ctx = ctx
        return ToolResult(
            tool_call_id=approval.get("tool_call_id") or "",
            content="raw provider output",
            meta={"status": "committed", "new_version": "2"},
        )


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


def test_approval_middleware_bound_create_uses_workspace_v2(tmp_path):
    repo = ApprovalRepository(str(tmp_path / "approval-bound-middleware.db"))
    tool = _ApprovalTool()
    reg = ToolRegistry()
    reg.register(tool)
    ctx = _bound_ctx(tmp_path)
    pipeline = Pipeline([ApprovalMiddleware(repo, reg)])

    result = asyncio.run(
        pipeline.run_tool(
            ctx,
            _call(),
            lambda: tool.invoke({"text": "x"}, ctx),
        )
    )

    assert result.meta["approval_requested"] is True
    rows = repo.list("tenant-a", authority=ctx.require_workspace_binding())
    assert len(rows) == 1
    assert rows[0]["request_hash_version"] == "workspace-approval-request-v2"


def test_gateway_resolve_bound_approval_revalidates_authority_and_commits_with_fence(monkeypatch, tmp_path):
    repo = ApprovalRepository(str(tmp_path / "approval-bound-gateway.db"))
    authority = _bound_authority()
    ctx = _bound_ctx(tmp_path)
    row = repo.create_or_get(
        ctx,
        _call(),
        idempotency_key="same-gateway",
        draft={"preview": {"count": 1}},
    )
    tool = _ApprovalTool()

    class Runtime:
        enabled = True

        def __init__(self):
            self.locator = None

        def list_profile_instances(self, actor):
            assert actor.tenant_id == "tenant-a"
            return (SimpleNamespace(project_id="crm", profile_key="crm"),)

        def resolve_enabled_authority(self, actor, *, project_id, profile_key=None):
            assert project_id == "crm"
            assert profile_key == "crm"
            return authority

        def revalidate_persisted_authority(self, **locator):
            self.locator = locator
            return authority

    async def identity(request, fallback_user="demo-user"):
        return Identity(
            user_id="checker-a",
            roles=["admin"],
            permissions=["*"],
            attrs={"tenant_id": "tenant-a"},
        )

    runtime = Runtime()
    monkeypatch.setattr(main, "_APPROVALS", repo)
    monkeypatch.setattr(main, "_COMMUNITY_WORKSPACE_RUNTIME", runtime)
    monkeypatch.setattr(main, "_identity", identity)
    monkeypatch.setattr(main, "_tenant_context", lambda ident, request=None: TenantContext(tenant_id="tenant-a"))
    monkeypatch.setattr(main, "_can_use", lambda ident, project, capability: True)
    monkeypatch.setattr(main, "_approval_tool", lambda tool_name: tool)

    resp = TestClient(main.app).post(
        f"/v1/approvals/{row['approval_id']}/resolve",
        headers={"Idempotency-Key": "resolve-gateway"},
        json={
            "decision": "approve",
            "expected_version": row["resource_version"],
            "reason": "approve with workspace authority",
            "ticket": "CHG-04C7",
        },
    )

    assert resp.status_code == 200
    payload = resp.json()
    committed = repo.get("tenant-a", row["approval_id"], authority=require_workspace_state_authority(authority))
    assert payload["status"] == "committed"
    assert committed["status"] == "committed"
    assert committed["commit_fence"]
    assert runtime.locator == {
        "installation_scope_id": "install-01",
        "tenant_id": "tenant-a",
        "workspace_id": "workspace-a",
        "project_id": "crm",
        "profile_key": "crm",
        "agent_instance_id": "agent-workspace-a",
        "workspace_version": 1,
        "agent_instance_version": 1,
    }
    assert tool.invoked == 1
    assert tool.last_ctx.workspace_binding.model_dump() == authority.binding.model_dump()
    assert tool.last_ctx.state["workspace_state_authority"] is authority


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


def test_approval_strict_create_requires_binding_before_sql(tmp_path):
    repo = ApprovalRepository(str(tmp_path / "approval.db"), require_workspace_binding=True)

    with pytest.raises(WorkspaceStateError) as caught:
        repo.create_or_get(
            _ctx(tmp_path),
            _call(),
            idempotency_key="same",
            draft={"preview": {"count": 1}},
        )

    assert caught.value.code == WORKSPACE_BINDING_REQUIRED
    with sqlite3.connect(tmp_path / "approval.db") as connection:
        assert connection.execute("select count(*) from approval_requests").fetchone()[0] == 0


def test_approval_bound_create_writes_v2_scope_and_v1_is_invisible(tmp_path):
    repo = ApprovalRepository(str(tmp_path / "approval-v2.db"))
    ctx = _bound_ctx(tmp_path)

    row = repo.create_or_get(ctx, _call(), idempotency_key="same", draft={"preview": {"count": 1}})

    assert row["workspace_id"] == "workspace-a"
    assert row["profile_key"] == "crm"
    assert row["agent_instance_id"] == "agent-workspace-a"
    assert row["request_hash_version"] == "workspace-approval-request-v2"
    assert row["idempotency_key_version"] == "workspace-approval-idempotency-v2"
    assert row["idempotency_scope_hash"]
    assert repo.get("tenant-a", row["approval_id"]) is None
    scoped = repo.get("tenant-a", row["approval_id"], authority=ctx.require_workspace_binding())
    assert scoped is not None
    assert scoped["approval_id"] == row["approval_id"]


def test_approval_content_ref_trigger_rejects_cross_workspace_parent(tmp_path):
    db_path = tmp_path / "approval-trigger.db"
    repo = ApprovalRepository(str(db_path))
    ctx = _bound_ctx(tmp_path)
    row = repo.create_or_get(ctx, _call(), idempotency_key="same", draft={"preview": {"count": 1}})

    with sqlite3.connect(db_path) as connection:
        with pytest.raises(sqlite3.IntegrityError) as caught:
            connection.execute(
                "insert into approval_content_refs("
                "content_ref,tenant_id,project,approval_id,classification,digest,content_json,created_at,"
                "installation_scope_id,workspace_id,profile_key,agent_instance_id,"
                "workspace_version,agent_instance_version"
                ") values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "approval-content:cross",
                    "tenant-a",
                    "crm",
                    row["approval_id"],
                    "confidential",
                    "digest",
                    "{}",
                    "2026-07-27T00:00:00",
                    "install-01",
                    "workspace-b",
                    "crm",
                    "agent-workspace-a",
                    1,
                    1,
                ),
            )

    assert str(caught.value) == WORKSPACE_STATE_INTEGRITY_ERROR


def test_approval_operation_trigger_rejects_cross_workspace_parent(tmp_path):
    db_path = tmp_path / "approval-operation-trigger.db"
    repo = ApprovalRepository(str(db_path))
    ctx = _bound_ctx(tmp_path)
    row = repo.create_or_get(ctx, _call(), idempotency_key="same", draft={"preview": {"count": 1}})

    with sqlite3.connect(db_path) as connection:
        with pytest.raises(sqlite3.IntegrityError) as caught:
            connection.execute(
                "insert into approval_operations("
                "operation_id,tenant_id,project,approval_id,operation,expected_version,"
                "idempotency_key,request_hash,status,maker_user_id,audit_intent_json,"
                "effect_contract_json,created_at,updated_at,installation_scope_id,"
                "workspace_id,profile_key,agent_instance_id,workspace_version,"
                "agent_instance_version,request_hash_version,resolution_hash_version,"
                "idempotency_key_version,idempotency_scope_hash,commit_fence,"
                "dispatch_claim_owner"
                ") values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "op-cross",
                    "tenant-a",
                    "crm",
                    row["approval_id"],
                    "write_plan",
                    "1",
                    "resolve-cross",
                    "hash",
                    "dispatching",
                    "maker-a",
                    "{}",
                    "{}",
                    "2026-07-27T00:00:00",
                    "2026-07-27T00:00:00",
                    "install-01",
                    "workspace-b",
                    "crm",
                    "agent-workspace-a",
                    1,
                    1,
                    "workspace-approval-request-v2",
                    "workspace-approval-resolution-v2",
                    "workspace-approval-idempotency-v2",
                    "scope-hash",
                    "fence",
                    "checker-a",
                ),
            )

    assert str(caught.value) == WORKSPACE_STATE_INTEGRITY_ERROR


def test_approval_reopen_rejects_same_name_fake_v3_trigger(tmp_path):
    db_path = tmp_path / "approval-fake-trigger.db"
    ApprovalRepository(str(db_path))
    with sqlite3.connect(db_path) as connection:
        connection.executescript(
            """
            drop trigger trg_approval_content_refs_ws_parent_v3_insert;
            create trigger trg_approval_content_refs_ws_parent_v3_insert
            before insert on approval_content_refs begin
              select 1;
            end;
            """
        )

    with pytest.raises(WorkspaceStateError) as caught:
        ApprovalRepository(str(db_path))

    assert caught.value.code == WORKSPACE_STATE_SCHEMA_NOT_EXPANDED


def test_approval_v2_request_hash_tamper_rejects_idempotent_retry(tmp_path):
    db_path = tmp_path / "approval-request-hash-tamper.db"
    repo = ApprovalRepository(str(db_path))
    ctx = _bound_ctx(tmp_path)
    row = repo.create_or_get(ctx, _call(), idempotency_key="same", draft={"preview": {"count": 1}})
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "update approval_requests set request_hash=? where approval_id=?",
            ("0" * 64, row["approval_id"]),
        )

    with pytest.raises(ApprovalIdempotencyConflict):
        repo.create_or_get(ctx, _call(), idempotency_key="same", draft={"preview": {"count": 1}})


def test_approval_old_unique_blocks_second_workspace_idempotency_overwrite(tmp_path):
    repo = ApprovalRepository(str(tmp_path / "approval-unique.db"))
    repo.create_or_get(
        _bound_ctx(tmp_path, workspace_id="workspace-a"),
        _call(),
        idempotency_key="same",
        draft={"preview": {"count": 1}},
    )

    with pytest.raises(WorkspaceStateError) as caught:
        repo.create_or_get(
            _bound_ctx(tmp_path, workspace_id="workspace-b"),
            _call(),
            idempotency_key="same",
            draft={"preview": {"count": 1}},
        )

    assert caught.value.code == WORKSPACE_STATE_LEGACY_UNIQUE_CONFLICT


def test_approval_begin_commit_claims_once_and_wrong_fence_cannot_commit(tmp_path):
    repo = ApprovalRepository(str(tmp_path / "approval-claim.db"))
    ctx = _bound_ctx(tmp_path)
    row = repo.create_or_get(ctx, _call(), idempotency_key="same", draft={"preview": {"count": 1}})
    authority = ctx.require_workspace_binding()
    resolve_hash = _resolve_hash_v2(row)

    committing = repo.begin_commit(
        "tenant-a",
        row["approval_id"],
        "checker-a",
        "reason",
        idempotency_key="resolve-1",
        request_hash=resolve_hash,
        expected_version=row["resource_version"],
        ticket="CHG-1",
        authority=authority,
    )
    replay = repo.begin_commit(
        "tenant-a",
        row["approval_id"],
        "checker-a",
        "reason",
        idempotency_key="resolve-1",
        request_hash=resolve_hash,
        expected_version=row["resource_version"],
        ticket="CHG-1",
        authority=authority,
    )

    assert committing["status"] == "committing"
    assert committing["dispatch_state"] == "dispatching"
    assert committing["active_operation_id"]
    assert committing["commit_fence"]
    assert replay["active_operation_id"] == committing["active_operation_id"]
    with sqlite3.connect(tmp_path / "approval-claim.db") as connection:
        assert connection.execute("select count(*) from approval_operations").fetchone()[0] == 1
    assert (
        repo.mark_committed(
            "tenant-a",
            row["approval_id"],
            {"count": 1},
            authority=authority,
            commit_fence="wrong-fence",
        )
        is None
    )
    committed = repo.mark_committed(
        "tenant-a",
        row["approval_id"],
        {"count": 1},
        authority=authority,
        commit_fence=committing["commit_fence"],
    )
    assert committed["status"] == "committed"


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
