from __future__ import annotations

import asyncio

from app.persistence.approval_repo import ApprovalRepository
from vango_harness.context import (
    Identity,
    RunContext,
    TenantContext,
    _trusted_workspace_run_binding,
)
from vango_harness.messages import Event, ToolCall, ToolResult
from vango_harness.middleware.approval import ApprovalMiddleware
from vango_harness.middleware.base import Middleware, Pipeline
from vango_harness.middleware.tool_governance import ToolGovernanceMiddleware
from vango_harness.middleware.workspace_binding import (
    WORKSPACE_BINDING_ARGUMENT_FORBIDDEN,
    WorkspaceBindingIntegrityMiddleware,
)
from vango_harness.subagents.executor import (
    PARENT_ALLOWED_TOOLS_STATE_KEY,
    SubagentExecutor,
)
from vango_harness.tools.base import ToolMetadata, ToolRegistry


_CRM_TOOL = "crm_marketing_analyze"
_ERP_TOOL = "erp_resource_analyze"


class _ExpandChildTools(Middleware):
    async def before_agent(self, ctx, messages):
        # Simulate a child RBAC/catalog that knows more tools than the parent
        # was ultimately allowed to expose.
        ctx.state["allowed_tools"] = [_CRM_TOOL, _ERP_TOOL, "task"]
        return None

    async def after_model(self, ctx, resp):
        # Also simulate an accidental expansion between model steps.
        ctx.state["allowed_tools"].append(_ERP_TOOL)
        return None


class _SecurityProbeLoop:
    def __init__(self, captured: dict):
        self.captured = captured
        self.pipeline = Pipeline([_ExpandChildTools()])

    async def run(self, ctx, messages):
        self.captured["run_ctx"] = ctx
        await self.pipeline.before_agent(ctx, messages)
        self.captured["visible_after_before_agent"] = list(ctx.state["allowed_tools"])

        executed: list[str] = []

        async def invoke_erp():
            executed.append(_ERP_TOOL)
            return ToolResult(tool_call_id="", content="erp")

        async def invoke_crm():
            executed.append(_CRM_TOOL)
            return ToolResult(tool_call_id="", content="crm")

        self.captured["denied"] = await self.pipeline.run_tool(
            ctx,
            ToolCall(id="erp-call", name=_ERP_TOOL, arguments={}),
            invoke_erp,
        )
        self.captured["allowed"] = await self.pipeline.run_tool(
            ctx,
            ToolCall(id="crm-call", name=_CRM_TOOL, arguments={}),
            invoke_crm,
        )
        await self.pipeline.after_model(ctx, object())
        self.captured["visible_after_model"] = list(ctx.state["allowed_tools"])
        self.captured["executed"] = executed
        yield Event(type="final", data={"content": "done"})


def _parent_context() -> RunContext:
    return RunContext(
        run_id="parent-run",
        thread_id="thread-1",
        request_id="request-1",
        trace_id="trace-1",
        channel="http",
        identity=Identity(
            user_id="user-1",
            roles=["analyst"],
            permissions=["agent:crm:marketing:read"],
        ),
        tenant_id="tenant-1",
        tenant=TenantContext(tenant_id="tenant-1", source="identity"),
        project="crm",
        state={
            "agent_profile": "crm",
            "profile_key": "crm",
            "profile_model": "model-for-crm",
            "allowed_tools": [_CRM_TOOL],
            "must_not_leak": "parent-only transient state",
        },
    )


def _bound_parent_context() -> RunContext:
    binding = _trusted_workspace_run_binding(
        installation_scope_id="community-installation",
        tenant_id="918273645",
        workspace_id="community-workspace",
        project_id="crm",
        profile_key="crm",
        agent_instance_id="community-agent-crm",
    )
    return RunContext(
        run_id="bound-parent-run",
        thread_id="bound-thread",
        identity=Identity(user_id="bound-user", roles=["analyst"]),
        tenant_id=binding.tenant_id,
        tenant=TenantContext(
            tenant_id=binding.tenant_id,
            source="authenticated",
        ),
        project=binding.project_id,
        workspace_binding=binding,
        state={
            "agent_profile": binding.profile_key,
            "profile_key": binding.profile_key,
            "allowed_tools": [_CRM_TOOL],
        },
    )


def test_subagent_inherits_trusted_context_and_parent_tool_ceiling() -> None:
    parent = _parent_context()
    parent_allowed_tools = parent.state["allowed_tools"]
    captured: dict = {}

    def factory(ctx):
        captured["factory_ctx"] = ctx
        return _SecurityProbeLoop(captured)

    result = asyncio.run(SubagentExecutor(factory).run("analyze crm", parent))
    child = captured["run_ctx"]

    assert result.status == "completed"
    assert captured["factory_ctx"] is child
    assert child is not parent
    assert child.run_id != parent.run_id

    # Comparing every RunContext field except the intentionally replaced
    # run/state fields also protects future trusted fields such as workspace_id.
    for field_name in RunContext.model_fields:
        if field_name not in {"run_id", "state"}:
            assert getattr(child, field_name) == getattr(parent, field_name)

    assert child.state["agent_profile"] == "crm"
    assert child.state["profile_key"] == "crm"
    assert child.state["profile_model"] == "model-for-crm"
    assert "must_not_leak" not in child.state
    assert child.state[PARENT_ALLOWED_TOOLS_STATE_KEY] == (_CRM_TOOL,)
    assert child.state["allowed_tools"] is not parent_allowed_tools

    assert captured["visible_after_before_agent"] == [_CRM_TOOL]
    assert captured["visible_after_model"] == [_CRM_TOOL]
    assert captured["executed"] == [_CRM_TOOL]
    assert captured["allowed"].is_error is False
    assert captured["denied"].is_error is True
    assert captured["denied"].meta == {
        "subagent_parent_tool_denied": _ERP_TOOL,
        "reason": "outside_parent_allowed_tools",
    }
    assert parent.state["allowed_tools"] == [_CRM_TOOL]


def test_subagent_without_parent_allowlist_fails_closed_to_no_tools() -> None:
    parent = _parent_context()
    parent.state.pop("allowed_tools")
    captured: dict = {}

    class _CaptureLoop:
        async def run(self, ctx, messages):
            captured["allowed_tools"] = ctx.state["allowed_tools"]
            captured["ceiling"] = ctx.state[PARENT_ALLOWED_TOOLS_STATE_KEY]
            yield Event(type="final", data={"content": "done"})

    result = asyncio.run(SubagentExecutor(lambda ctx: _CaptureLoop()).run("work", parent))

    assert result.status == "completed"
    assert captured["allowed_tools"] == []
    assert captured["ceiling"] == ()


def test_workspace_scope_preflight_precedes_parent_tool_ceiling() -> None:
    parent = _bound_parent_context()
    captured: dict = {}

    class _MixedPreflightLoop:
        def __init__(self) -> None:
            self.pipeline = Pipeline(
                [WorkspaceBindingIntegrityMiddleware(required=True)]
            )

        async def run(self, ctx, messages):
            del messages
            captured["middleware_order"] = [
                type(middleware).__name__
                for middleware in self.pipeline.mws
            ]
            captured["result"] = await self.pipeline.before_tool_call(
                ctx,
                ToolCall(
                    id="mixed-denial",
                    name=_ERP_TOOL,
                    arguments={"tenant_id": "scope-secret-never-record"},
                ),
            )
            yield Event(type="final", data={"content": "done"})

    result = asyncio.run(
        SubagentExecutor(
            lambda ctx: _MixedPreflightLoop(),
            workspace_binding_required=True,
        ).run("work", parent)
    )

    assert result.status == "completed"
    assert captured["middleware_order"][0] == (
        "WorkspaceBindingIntegrityMiddleware"
    )
    assert captured["result"].meta["code"] == (
        WORKSPACE_BINDING_ARGUMENT_FORBIDDEN
    )
    assert "subagent_parent_tool_denied" not in captured["result"].meta


class _HighRiskApprovalTool:
    description = "approval probe"
    parameters = {"type": "object", "properties": {}}
    metadata = ToolMetadata(
        side_effect="write",
        requires_approval=True,
        risk_level="high",
        audit_level="high",
        rate_limit="1/min",
    )

    def __init__(self, name: str) -> None:
        self.name = name
        self.prepared = 0
        self.invoked = 0

    async def prepare_approval(self, args, ctx):
        self.prepared += 1
        return {
            "idempotency_key": f"{self.name}-approval",
            "preview": {"count": 1},
            "message": "pending",
        }

    async def invoke(self, args, ctx):
        self.invoked += 1
        return ToolResult(tool_call_id="", content="committed")


def test_parent_tool_invocation_ceiling_precedes_governance_and_approval(tmp_path) -> None:
    parent = _parent_context()
    denied_tool = _HighRiskApprovalTool(_ERP_TOOL)
    allowed_tool = _HighRiskApprovalTool(_CRM_TOOL)
    registry = ToolRegistry()
    registry.register(denied_tool)
    registry.register(allowed_tool)
    approval_repo = ApprovalRepository(str(tmp_path / "approval.db"))
    governance = ToolGovernanceMiddleware(registry)
    captured: dict = {}

    class _ApprovalProbeLoop:
        def __init__(self):
            self.pipeline = Pipeline(
                [
                    governance,
                    ApprovalMiddleware(approval_repo, registry),
                ]
            )

        async def run(self, ctx, messages):
            async def invoke_denied():
                return await denied_tool.invoke({}, ctx)

            async def invoke_allowed():
                return await allowed_tool.invoke({}, ctx)

            captured["denied"] = await self.pipeline.run_tool(
                ctx,
                ToolCall(id="denied-call", name=_ERP_TOOL, arguments={}),
                invoke_denied,
            )
            captured["allowed"] = await self.pipeline.run_tool(
                ctx,
                ToolCall(id="allowed-call", name=_CRM_TOOL, arguments={}),
                invoke_allowed,
            )
            yield Event(type="final", data={"content": "done"})

    result = asyncio.run(
        SubagentExecutor(lambda ctx: _ApprovalProbeLoop()).run("work", parent)
    )
    rows = approval_repo.list("tenant-1")

    assert result.status == "completed"
    assert denied_tool.prepared == 0
    assert denied_tool.invoked == 0
    assert captured["denied"].meta["reason"] == "outside_parent_allowed_tools"
    assert all(key[0] != _ERP_TOOL for key in governance._limiters)
    assert all(row["tool_name"] != _ERP_TOOL for row in rows)
    assert allowed_tool.prepared == 1
    assert allowed_tool.invoked == 0
    assert captured["allowed"].meta["approval_requested"] is True
    assert [row["tool_name"] for row in rows] == [_CRM_TOOL]
