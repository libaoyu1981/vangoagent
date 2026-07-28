from __future__ import annotations

import asyncio

import pytest

from vango_harness.context import (
    Identity,
    RunContext,
    TenantContext,
    WorkspaceBindingError,
    WorkspaceRunBinding,
    _trusted_workspace_run_binding,
    workspace_binding_metrics_snapshot,
)
from vango_harness.messages import Message, Role, ToolCall, ToolResult
from vango_harness.middleware.base import Middleware, Pipeline
from vango_harness.middleware.workspace_binding import (
    WORKSPACE_BINDING_ARGUMENT_FORBIDDEN,
    WorkspaceBindingIntegrityMiddleware,
)
from vango_harness.models.base import ChatChunk, ChatResponse, ModelRequest


class _BindingRejected(RuntimeError):
    pass


class _ContextProbe:
    def __init__(self, *, has_binding: bool, reject: bool = False) -> None:
        self.workspace_binding = object() if has_binding else None
        self.reject = reject
        self.require_calls = 0
        self.optional_calls = 0

    def require_workspace_binding(self, *, stage: str = "context"):
        del stage
        self.require_calls += 1
        if self.reject:
            raise _BindingRejected("safe binding rejection")
        return self.workspace_binding

    def optional_workspace_binding(self, *, stage: str = "context"):
        del stage
        self.optional_calls += 1
        if self.reject:
            raise _BindingRejected("safe binding rejection")
        return self.workspace_binding


def _messages() -> list[Message]:
    return [Message(role=Role.USER, content="hello")]


def _request() -> ModelRequest:
    return ModelRequest(model="test-model", messages=_messages())


def _response() -> ChatResponse:
    return ChatResponse(
        message=Message(role=Role.ASSISTANT, content="ok"),
        finish_reason="stop",
    )


def _workspace_binding(*, trusted: bool) -> WorkspaceRunBinding:
    values = {
        "installation_scope_id": "community-installation",
        "tenant_id": "tenant-a",
        "workspace_id": "workspace-a",
        "project_id": "crm",
        "profile_key": "crm",
        "agent_instance_id": "agent-crm",
    }
    if trusted:
        return _trusted_workspace_run_binding(**values)
    return WorkspaceRunBinding(**values)


def _real_context(
    *,
    trusted: bool,
    state: dict | None = None,
) -> RunContext:
    return RunContext(
        run_id="run-a",
        thread_id="thread-a",
        identity=Identity(user_id="user-a"),
        tenant_id="tenant-a",
        tenant=TenantContext(tenant_id="tenant-a", source="authenticated"),
        project="crm",
        workspace_binding=_workspace_binding(trusted=trusted),
        state=dict(state or {}),
    )


async def _exercise_pipeline(
    middleware: WorkspaceBindingIntegrityMiddleware,
    ctx: _ContextProbe,
) -> tuple[ChatResponse, list[ChatChunk], ToolResult]:
    pipeline = Pipeline([middleware])
    messages = _messages()
    request = _request()
    response = _response()

    assert await pipeline.before_agent(ctx, messages) is None
    assert await pipeline.before_model(ctx, request) is None

    async def model_call() -> ChatResponse:
        return response

    model_result = await pipeline.run_model(ctx, request, model_call)

    async def model_stream():
        yield ChatChunk(delta_content="ok")

    chunks = [
        chunk async for chunk in pipeline.run_model_stream(ctx, request, model_stream)
    ]

    async def tool_call() -> ToolResult:
        return ToolResult(tool_call_id="call-1", content="ok")

    tool_result = await pipeline.run_tool(
        ctx,
        ToolCall(id="call-1", name="read_only", arguments={"query": "ok"}),
        tool_call,
    )
    assert await pipeline.after_model(ctx, response) is None
    await pipeline.after_agent(ctx, messages)
    return model_result, chunks, tool_result


def test_required_binding_validates_every_pipeline_boundary():
    ctx = _ContextProbe(has_binding=True)

    model_result, chunks, tool_result = asyncio.run(
        _exercise_pipeline(WorkspaceBindingIntegrityMiddleware(required=True), ctx)
    )

    assert model_result.message.content == "ok"
    assert [chunk.delta_content for chunk in chunks] == ["ok"]
    assert tool_result.content == "ok"
    assert ctx.require_calls == 12
    assert ctx.optional_calls == 0


def test_optional_mode_skips_legacy_context_without_binding():
    ctx = _ContextProbe(has_binding=False)

    asyncio.run(
        _exercise_pipeline(WorkspaceBindingIntegrityMiddleware(required=False), ctx)
    )

    assert ctx.require_calls == 0
    assert ctx.optional_calls == 12


def test_optional_mode_still_rejects_an_invalid_present_binding():
    ctx = _ContextProbe(has_binding=True, reject=True)

    with pytest.raises(_BindingRejected, match="safe binding rejection"):
        asyncio.run(
            WorkspaceBindingIntegrityMiddleware(required=False).before_agent(
                ctx,
                _messages(),
            )
        )

    assert ctx.require_calls == 0
    assert ctx.optional_calls == 1


def test_required_mode_fails_closed_before_model_or_tool_downstream():
    middleware = WorkspaceBindingIntegrityMiddleware(required=True)
    ctx = _ContextProbe(has_binding=False, reject=True)
    model_called = False
    tool_called = False

    async def model_call() -> ChatResponse:
        nonlocal model_called
        model_called = True
        return _response()

    async def tool_call() -> ToolResult:
        nonlocal tool_called
        tool_called = True
        return ToolResult(tool_call_id="call-1", content="unsafe")

    async def run() -> None:
        with pytest.raises(_BindingRejected, match="safe binding rejection"):
            await middleware.wrap_model_call(ctx, _request(), model_call)
        with pytest.raises(_BindingRejected, match="safe binding rejection"):
            await middleware.wrap_tool_call(
                ctx,
                ToolCall(id="call-1", name="read_only", arguments={}),
                tool_call,
            )

    asyncio.run(run())

    assert model_called is False
    assert tool_called is False


@pytest.mark.parametrize(
    "scope_key",
    [
        "tenant_id",
        "tenantId",
        "tenant-id",
        "workspace_id",
        "workspaceId",
        "workspace.id",
        "installation_scope_id",
        "installationScopeId",
        "project_id",
        "projectId",
        "profile_key",
        "profileKey",
        "profile-key",
        "agent_instance_id",
        "agentInstanceId",
        "workspace_binding",
        "workspaceBinding",
    ],
)
def test_tool_arguments_recursively_reject_snake_and_camel_scope_keys(
    scope_key: str,
):
    middleware = WorkspaceBindingIntegrityMiddleware(required=False)
    ctx = _ContextProbe(has_binding=True)
    called = False
    secret = f"do-not-echo-{scope_key}"

    async def tool_call() -> ToolResult:
        nonlocal called
        called = True
        return ToolResult(tool_call_id="call-1", content="unsafe")

    result = asyncio.run(
        middleware.wrap_tool_call(
            ctx,
            ToolCall(
                id="call-1",
                name="read_only",
                arguments={"outer": [{"inner": {scope_key: secret}}]},
            ),
            tool_call,
        )
    )

    assert called is False
    assert result.is_error is True
    assert result.content == (
        "Tool call rejected: runtime scope arguments are not allowed."
    )
    assert result.meta == {
        "workspace_binding_denied": True,
        "code": WORKSPACE_BINDING_ARGUMENT_FORBIDDEN,
    }
    assert secret not in result.model_dump_json()


def test_optional_unbound_enterprise_context_keeps_scope_argument_compatibility():
    middleware = WorkspaceBindingIntegrityMiddleware(required=False)
    ctx = _ContextProbe(has_binding=False)
    called = False

    async def tool_call() -> ToolResult:
        nonlocal called
        called = True
        return ToolResult(tool_call_id="call-1", content="enterprise-compatible")

    result = asyncio.run(
        middleware.wrap_tool_call(
            ctx,
            ToolCall(
                id="call-1",
                name="enterprise_extension",
                arguments={"tenant_id": "business-field"},
            ),
            tool_call,
        )
    )

    assert called is True
    assert result.content == "enterprise-compatible"


def test_pipeline_tool_preflight_rejects_before_tool_wrapper_or_base_call():
    middleware = WorkspaceBindingIntegrityMiddleware(required=False)
    ctx = _ContextProbe(has_binding=True)
    call = ToolCall(
        id="call-1",
        name="read_only",
        arguments={"workspace-id": "do-not-emit"},
    )

    before, _ = workspace_binding_metrics_snapshot()
    result = asyncio.run(Pipeline([middleware]).before_tool_call(ctx, call))
    after, _ = workspace_binding_metrics_snapshot()

    assert result is not None
    assert result.meta["code"] == WORKSPACE_BINDING_ARGUMENT_FORBIDDEN
    assert "do-not-emit" not in result.model_dump_json()
    assert after[("tool_gate", "argument_forbidden")] == (
        before.get(("tool_gate", "argument_forbidden"), 0) + 1
    )


def test_tool_argument_string_content_does_not_trigger_scope_rejection():
    middleware = WorkspaceBindingIntegrityMiddleware(required=False)
    ctx = _ContextProbe(has_binding=False)
    called = False

    async def tool_call() -> ToolResult:
        nonlocal called
        called = True
        return ToolResult(tool_call_id="call-1", content="ok")

    result = asyncio.run(
        middleware.wrap_tool_call(
            ctx,
            ToolCall(
                id="call-1",
                name="read_only",
                arguments={
                    "query": "Explain workspace_id and tenantId in plain text.",
                    "notes": [
                        "agent_instance_id",
                        {"field_name": "profileKey"},
                    ],
                    "project_name": "workspace_id",
                },
            ),
            tool_call,
        )
    )

    assert called is True
    assert result.is_error is False
    assert result.content == "ok"


def test_real_required_context_rejects_missing_binding():
    ctx = RunContext(
        run_id="run-unbound",
        thread_id="thread-unbound",
        identity=Identity(user_id="user-a"),
        tenant_id="tenant-a",
        tenant=TenantContext(tenant_id="tenant-a", source="authenticated"),
        project="crm",
    )

    with pytest.raises(WorkspaceBindingError) as exc_info:
        asyncio.run(
            WorkspaceBindingIntegrityMiddleware(required=True).before_agent(
                ctx,
                _messages(),
            )
        )

    assert exc_info.value.code == "WORKSPACE_BINDING_REQUIRED"


def test_real_optional_context_rejects_untrusted_present_binding():
    ctx = _real_context(trusted=False)

    with pytest.raises(WorkspaceBindingError) as exc_info:
        asyncio.run(
            WorkspaceBindingIntegrityMiddleware(required=False).before_agent(
                ctx,
                _messages(),
            )
        )

    assert exc_info.value.code == "WORKSPACE_BINDING_UNTRUSTED"


@pytest.mark.parametrize(
    "mutation",
    (
        "proof_only",
        "proof_and_projections",
        "same_trusted_replacement",
        "different_trusted_replacement",
    ),
)
def test_optional_middleware_rejects_downgrade_before_call_next(
    mutation: str,
) -> None:
    ctx = _real_context(trusted=True)
    middleware = WorkspaceBindingIntegrityMiddleware(required=False)
    asyncio.run(middleware.before_agent(ctx, _messages()))
    called = 0

    if mutation in {"proof_only", "proof_and_projections"}:
        object.__setattr__(ctx, "workspace_binding", None)
        if mutation == "proof_and_projections":
            for field_name in (
                "installation_scope_id",
                "workspace_id",
                "profile_key",
                "agent_instance_id",
            ):
                object.__setattr__(ctx, field_name, "")
    else:
        workspace_id = (
            "workspace-a"
            if mutation == "same_trusted_replacement"
            else "workspace-replacement"
        )
        replacement = _trusted_workspace_run_binding(
            installation_scope_id="community-installation",
            tenant_id="tenant-a",
            workspace_id=workspace_id,
            project_id="crm",
            profile_key="crm",
            agent_instance_id="agent-crm",
        )
        object.__setattr__(ctx, "workspace_binding", replacement)
        object.__setattr__(ctx, "workspace_id", workspace_id)

    async def model_call() -> ChatResponse:
        nonlocal called
        called += 1
        return _response()

    with pytest.raises(WorkspaceBindingError) as caught:
        asyncio.run(
            middleware.wrap_model_call(
                ctx,
                _request(),
                model_call,
            )
        )

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"
    assert called == 0


def test_optional_middleware_damaged_context_cannot_disable_tool_scope_gate() -> None:
    ctx = _real_context(trusted=True)
    middleware = WorkspaceBindingIntegrityMiddleware(required=False)
    asyncio.run(middleware.before_agent(ctx, _messages()))
    object.__setattr__(ctx, "workspace_binding", None)
    for field_name in (
        "installation_scope_id",
        "workspace_id",
        "profile_key",
        "agent_instance_id",
    ):
        object.__setattr__(ctx, field_name, "")
    called = 0

    async def tool_call() -> ToolResult:
        nonlocal called
        called += 1
        return ToolResult(tool_call_id="call-1", content="unsafe")

    with pytest.raises(WorkspaceBindingError) as caught:
        asyncio.run(
            middleware.wrap_tool_call(
                ctx,
                ToolCall(
                    id="call-1",
                    name="read_only",
                    arguments={"tenant_id": "forged"},
                ),
                tool_call,
            )
        )

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"
    assert called == 0


def test_real_after_model_rejects_profile_state_mirror_drift():
    ctx = _real_context(
        trusted=True,
        state={"profile_key": "crm", "agent_profile": "crm"},
    )
    middleware = WorkspaceBindingIntegrityMiddleware(required=True)
    asyncio.run(middleware.before_agent(ctx, _messages()))
    ctx.state["agent_profile"] = "mall"

    with pytest.raises(WorkspaceBindingError) as exc_info:
        asyncio.run(middleware.after_model(ctx, _response()))

    assert exc_info.value.code == "WORKSPACE_BINDING_STATE_SHADOWED"


def test_final_model_boundary_rejects_shadow_written_by_later_middleware():
    class _LateShadow(Middleware):
        async def after_model(self, ctx, resp):
            ctx.state["agent_instance_id"] = "forged-agent"
            return None

    ctx = _real_context(trusted=True)
    pipeline = Pipeline(
        [
            WorkspaceBindingIntegrityMiddleware(required=True),
            _LateShadow(),
        ]
    )

    with pytest.raises(WorkspaceBindingError) as exc_info:
        asyncio.run(pipeline.after_model(ctx, _response()))

    assert exc_info.value.code == "WORKSPACE_BINDING_STATE_SHADOWED"


def test_real_bound_context_rejects_scope_tool_arguments_before_call_next():
    ctx = _real_context(trusted=True)
    middleware = WorkspaceBindingIntegrityMiddleware(required=True)
    called = 0

    async def tool_call() -> ToolResult:
        nonlocal called
        called += 1
        return ToolResult(tool_call_id="call-1", content="unsafe")

    result = asyncio.run(
        middleware.wrap_tool_call(
            ctx,
            ToolCall(
                id="call-1",
                name="read_only",
                arguments={"filters": [{"workspaceId": "forged-workspace"}]},
            ),
            tool_call,
        )
    )

    assert called == 0
    assert result.is_error is True
    assert result.meta["code"] == WORKSPACE_BINDING_ARGUMENT_FORBIDDEN
    assert "forged-workspace" not in result.model_dump_json()


def test_real_bound_context_allows_scope_words_in_string_values():
    ctx = _real_context(trusted=True)
    middleware = WorkspaceBindingIntegrityMiddleware(required=True)
    called = 0

    async def tool_call() -> ToolResult:
        nonlocal called
        called += 1
        return ToolResult(tool_call_id="call-1", content="ok")

    result = asyncio.run(
        middleware.wrap_tool_call(
            ctx,
            ToolCall(
                id="call-1",
                name="read_only",
                arguments={"query": "What does workspace_id mean?"},
            ),
            tool_call,
        )
    )

    assert called == 1
    assert result.is_error is False
