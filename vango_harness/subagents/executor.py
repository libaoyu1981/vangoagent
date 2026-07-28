"""子 Agent 执行器：跑一个聚焦子助手完成单个子任务，返回其答案与溯源。

子助手用 loop_factory 提供的 AgentLoop（同批数据工具、不含 task → 无递归）；
继承父 ctx.identity（RBAC/RLS/审计身份一致），独立 run_id 与 state。

韧性（P1）：超时上限 + 超时回收部分结果（不让一个慢子任务拖死整条 SSE）、
耗时/工具数结构化回灌（可观测）、异常按类型归并。
"""
from __future__ import annotations

import asyncio
import time
import uuid

from ..budget import BUDGET_METER_STATE_KEY, BUDGET_POLICY_STATE_KEY
from ..context import RunContext
from ..messages import Message, Role, ToolCall, ToolResult
from ..middleware.base import Middleware
from ..middleware.workspace_binding import WorkspaceBindingIntegrityMiddleware
from ..run_events import SINK_STATE_KEY
from .result import SubagentResult


PARENT_ALLOWED_TOOLS_STATE_KEY = "_subagent_parent_allowed_tools"
_PROFILE_STATE_KEYS = ("agent_profile", "profile_key", "profile_model")


def _tool_names(value: object) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(
        dict.fromkeys(
            name.strip()
            for name in value
            if isinstance(name, str) and name.strip()
        )
    )


def _parent_tool_denial(call: ToolCall, allowed: frozenset[str]) -> ToolResult | None:
    if call.name in allowed:
        return None
    return ToolResult(
        tool_call_id=call.id,
        content=f"拒绝：子 Agent 不得扩大父级工具权限调用 {call.name}",
        is_error=True,
        meta={
            "subagent_parent_tool_denied": call.name,
            "reason": "outside_parent_allowed_tools",
        },
    )


class _ParentToolInvocationCeilingMiddleware(Middleware):
    """Outermost call gate, before governance, approval, rate limits and invoke."""

    def __init__(self, allowed_tools: tuple[str, ...]) -> None:
        self._allowed = frozenset(allowed_tools)

    async def before_tool_call(self, ctx: RunContext, call: ToolCall) -> ToolResult | None:
        return _parent_tool_denial(call, self._allowed)

    async def wrap_tool_call(self, ctx: RunContext, call: ToolCall, call_next):
        denial = _parent_tool_denial(call, self._allowed)
        if denial is not None:
            return denial
        return await call_next()


class _ParentToolSchemaCeilingMiddleware(Middleware):
    """Final schema-state intersection after child RBAC/catalog expansion."""

    def __init__(self, allowed_tools: tuple[str, ...]) -> None:
        self._allowed = frozenset(allowed_tools)

    def _intersect(self, ctx: RunContext) -> None:
        visible = _tool_names(ctx.state.get("allowed_tools"))
        ctx.state["allowed_tools"] = [name for name in visible if name in self._allowed]

    async def before_agent(self, ctx: RunContext, messages):
        self._intersect(ctx)
        return None

    async def before_model(self, ctx: RunContext, req):
        # Preserve the ceiling if a later hook changed state between model
        # steps. AgentLoop also filters schemas from the same state.
        self._intersect(ctx)
        return None

    async def after_model(self, ctx: RunContext, resp):
        self._intersect(ctx)
        return None


def _install_parent_tool_ceiling(loop: object, allowed_tools: tuple[str, ...]) -> None:
    """Install an outer invocation gate and final schema-state intersection."""

    pipeline = getattr(loop, "pipeline", None)
    middlewares = getattr(pipeline, "mws", None)
    if isinstance(middlewares, list):
        workspace_indexes = [
            index
            for index, middleware in enumerate(middlewares)
            if isinstance(middleware, WorkspaceBindingIntegrityMiddleware)
        ]
        insert_at = max(workspace_indexes) + 1 if workspace_indexes else 0
        middlewares.insert(
            insert_at,
            _ParentToolInvocationCeilingMiddleware(allowed_tools),
        )
        middlewares.append(_ParentToolSchemaCeilingMiddleware(allowed_tools))


def _classify(e: Exception) -> str:
    name, s = type(e).__name__.lower(), str(e).lower()
    if "permission" in s or "rbac" in s or "denied" in s or "越权" in s:
        return "rbac"
    if "timeout" in name or "timeout" in s:
        return "timeout"
    if "connect" in name or "http" in name or "httpx" in s:
        return "model"
    if "sql" in s or "psycopg" in s or "database" in s:
        return "data"
    return "unknown"


class SubagentExecutor:
    def __init__(
        self,
        loop_factory,
        max_steps: int = 4,
        timeout: float = 60.0,
        *,
        workspace_binding_required: bool = False,
    ):
        self.loop_factory = loop_factory  # (ctx) -> AgentLoop（子助手，无 task；可据 ctx.project 选提示/工具）
        self.max_steps = max_steps
        self.timeout = timeout
        self.workspace_binding_required = bool(workspace_binding_required)

    async def run(self, prompt: str, ctx: RunContext) -> SubagentResult:
        if self.workspace_binding_required:
            ctx.require_workspace_binding(stage="subagent")
        child_state = {
            key: ctx.state[key]
            for key in (SINK_STATE_KEY, BUDGET_POLICY_STATE_KEY, BUDGET_METER_STATE_KEY)
            if key in ctx.state
        }
        for key in _PROFILE_STATE_KEYS:
            if key in ctx.state:
                child_state[key] = ctx.state[key]
        parent_allowed_tools = _tool_names(ctx.state.get("allowed_tools"))
        child_state["allowed_tools"] = list(parent_allowed_tools)
        child_state[PARENT_ALLOWED_TOOLS_STATE_KEY] = parent_allowed_tools
        # derive_child is the narrow security boundary: scope fields cannot be
        # updated, and a bound child retains the exact immutable binding object.
        sub_ctx = ctx.derive_child(
            run_id=str(uuid.uuid4()),
            state=child_state,
        )
        if self.workspace_binding_required:
            sub_ctx.require_workspace_binding(stage="subagent")
        loop = self.loop_factory(sub_ctx)
        _install_parent_tool_ceiling(loop, parent_allowed_tools)
        msgs = [Message(role=Role.USER, content=prompt)]
        t0 = time.perf_counter()

        def ms() -> int:
            return int((time.perf_counter() - t0) * 1000)

        def trace() -> list:
            return sub_ctx.state.get("tool_trace", [])

        async def consume() -> str:
            final = ""
            async for ev in loop.run(sub_ctx, msgs):
                if ev.type == "final":
                    final = ev.data.get("content", "")
            return final

        try:
            final = await asyncio.wait_for(consume(), timeout=self.timeout)
        except (asyncio.TimeoutError, TimeoutError):
            partial = next((m.content for m in reversed(msgs) if m.role == Role.ASSISTANT and m.content), "")
            answer = (partial or "(子任务超时，无部分结果)") + f"\n（注：子任务超时 {self.timeout:.0f}s，以上为已得到的部分结果）"
            return SubagentResult(status="timeout", answer=answer, tool_trace=trace(),
                                  duration_ms=ms(), tool_count=len(trace()), error_type="timeout")
        except Exception as e:
            et = _classify(e)
            return SubagentResult(status="failed", answer=f"子任务失败（{et}）：{type(e).__name__}: {e}",
                                  tool_trace=trace(), duration_ms=ms(), tool_count=len(trace()), error_type=et)
        return SubagentResult(status="completed", answer=final or "(无结果)", tool_trace=trace(),
                              duration_ms=ms(), tool_count=len(trace()))
