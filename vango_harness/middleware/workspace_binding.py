"""Fail-closed integrity checks for trusted Workspace run bindings."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping

from vango_harness.context import (
    RunContext,
    WorkspaceRunScopeSnapshot,
    record_workspace_binding_rejection,
)
from vango_harness.messages import Message, ToolCall, ToolResult
from vango_harness.models.base import ChatChunk, ChatResponse, ModelRequest

from .base import Middleware

WORKSPACE_BINDING_ARGUMENT_FORBIDDEN = "WORKSPACE_BINDING_ARGUMENT_FORBIDDEN"

_FORBIDDEN_SCOPE_KEY_TOKENS = frozenset(
    {
        "agentinstanceid",
        "installationscopeid",
        "profilekey",
        "projectid",
        "tenantid",
        "workspacebinding",
        "workspaceid",
    }
)


def _is_forbidden_scope_key(value: object) -> bool:
    if not isinstance(value, str):
        return False
    normalized = "".join(char for char in value.casefold() if char.isalnum())
    return normalized in _FORBIDDEN_SCOPE_KEY_TOKENS


def _contains_forbidden_scope_key(value: object) -> bool:
    """Inspect JSON-like containers without treating string content as a key."""

    pending = [value]
    visited: set[int] = set()
    while pending:
        current = pending.pop()
        if isinstance(current, Mapping):
            marker = id(current)
            if marker in visited:
                continue
            visited.add(marker)
            for key, nested in current.items():
                if _is_forbidden_scope_key(key):
                    return True
                pending.append(nested)
        elif isinstance(current, (list, tuple, set, frozenset)):
            marker = id(current)
            if marker in visited:
                continue
            visited.add(marker)
            pending.extend(current)
    return False


class WorkspaceBindingIntegrityMiddleware(Middleware):
    """Validate trusted scope at every runtime boundary.

    ``required=False`` preserves legacy contexts that have no Workspace binding,
    while still validating any context that does carry one.
    """

    def __init__(self, required: bool) -> None:
        self.required = bool(required)

    def _validated_scope(
        self,
        ctx: RunContext,
        *,
        stage: str,
    ) -> WorkspaceRunScopeSnapshot | None:
        if self.required:
            return ctx.require_workspace_binding(stage=stage)
        return ctx.optional_workspace_binding(stage=stage)

    def _require_if_applicable(self, ctx: RunContext, *, stage: str) -> None:
        self._validated_scope(ctx, stage=stage)

    def _tool_denial_if_applicable(
        self,
        ctx: RunContext,
        call: ToolCall,
    ) -> ToolResult | None:
        scope = self._validated_scope(ctx, stage="tool_gate")
        if scope is None or not _contains_forbidden_scope_key(call.arguments):
            return None
        record_workspace_binding_rejection(
            stage="tool_gate",
            code=WORKSPACE_BINDING_ARGUMENT_FORBIDDEN,
        )
        return ToolResult(
            tool_call_id=call.id,
            content="Tool call rejected: runtime scope arguments are not allowed.",
            is_error=True,
            meta={
                "workspace_binding_denied": True,
                "code": WORKSPACE_BINDING_ARGUMENT_FORBIDDEN,
            },
        )

    async def before_agent(
        self,
        ctx: RunContext,
        messages: list[Message],
    ):
        self._require_if_applicable(ctx, stage="context")
        return None

    async def before_model(
        self,
        ctx: RunContext,
        req: ModelRequest,
    ):
        self._require_if_applicable(ctx, stage="model_gate")
        return None

    async def before_tool_call(
        self,
        ctx: RunContext,
        call: ToolCall,
    ) -> ToolResult | None:
        return self._tool_denial_if_applicable(ctx, call)

    async def finalize_before_model(
        self,
        ctx: RunContext,
        req: ModelRequest,
    ) -> None:
        self._require_if_applicable(ctx, stage="model_gate")

    async def wrap_model_call(
        self,
        ctx: RunContext,
        req: ModelRequest,
        call_next: Callable[[], Awaitable[ChatResponse]],
    ) -> ChatResponse:
        self._require_if_applicable(ctx, stage="model_gate")
        response = await call_next()
        self._require_if_applicable(ctx, stage="model_gate")
        return response

    async def wrap_model_stream(
        self,
        ctx: RunContext,
        req: ModelRequest,
        call_next: Callable[[], AsyncIterator[ChatChunk]],
    ) -> AsyncIterator[ChatChunk]:
        self._require_if_applicable(ctx, stage="model_gate")
        async for chunk in call_next():
            yield chunk
        self._require_if_applicable(ctx, stage="model_gate")

    async def wrap_tool_call(
        self,
        ctx: RunContext,
        call: ToolCall,
        call_next: Callable[[], Awaitable[ToolResult]],
    ) -> ToolResult:
        denial = self._tool_denial_if_applicable(ctx, call)
        if denial is not None:
            return denial
        result = await call_next()
        self._require_if_applicable(ctx, stage="tool_gate")
        return result

    async def after_model(
        self,
        ctx: RunContext,
        resp: ChatResponse,
    ):
        self._require_if_applicable(ctx, stage="model_gate")
        return None

    async def finalize_after_model(
        self,
        ctx: RunContext,
        resp: ChatResponse,
    ) -> None:
        self._require_if_applicable(ctx, stage="model_gate")

    async def after_agent(
        self,
        ctx: RunContext,
        messages: list[Message],
    ) -> None:
        self._require_if_applicable(ctx, stage="context")
