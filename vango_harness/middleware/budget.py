from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Awaitable, Callable

from vango_harness.budget.exceptions import BudgetExceeded
from vango_harness.budget.meter import BUDGET_METER_STATE_KEY, BudgetMeter
from vango_harness.budget.policy import BUDGET_POLICY_STATE_KEY, BudgetLimits, BudgetPolicy
from vango_harness.command import Command
from vango_harness.context import RunContext
from vango_harness.messages import Message, ToolCall, ToolResult
from vango_harness.middleware.base import Middleware
from vango_harness.models.base import ChatChunk, ChatResponse, ModelRequest
from vango_harness.run_events import record_run_event
from vango_harness.token import estimate_messages_tokens, estimate_tokens


class BudgetMiddleware(Middleware):
    def __init__(self, policy: BudgetPolicy):
        self.policy = policy

    async def before_agent(self, ctx: RunContext, messages: list[Message]) -> Command | None:
        meter = self._meter(ctx)
        if meter.limits.kill_switch:
            payload = {"budget_blocked": True, "reason": "kill_switch", **meter.summary()}
            await record_run_event(ctx, "budget_kill_switch", payload)
            raise BudgetExceeded("kill_switch", 1, 0)
        await record_run_event(ctx, "budget_started", meter.summary())
        return None

    async def before_model(self, ctx: RunContext, req: ModelRequest) -> Command | None:
        meter = self._meter(ctx)
        if not meter.limits.enabled:
            return None
        await self._consume(ctx, meter, "steps", 1)
        await self._consume(ctx, meter, "model_calls", 1)
        await self._consume(ctx, meter, "input_tokens", estimate_messages_tokens(req.messages))
        return None

    async def wrap_model_call(
        self, ctx: RunContext, req: ModelRequest, call_next: Callable[[], Awaitable[ChatResponse]]
    ) -> ChatResponse:
        resp = await call_next()
        meter = self._meter(ctx)
        if meter.limits.enabled:
            usage = resp.usage or {}
            out_tokens = int(usage.get("completion_tokens") or estimate_tokens(resp.message.content))
            await self._consume(ctx, meter, "output_tokens", out_tokens)
            await self._consume_cost(ctx, meter, usage)
        return resp

    async def wrap_model_stream(
        self, ctx: RunContext, req: ModelRequest, call_next: Callable[[], AsyncIterator[ChatChunk]]
    ) -> AsyncIterator[ChatChunk]:
        meter = self._meter(ctx)
        async for chunk in call_next():
            if meter.limits.enabled:
                await self._consume(ctx, meter, "output_tokens", estimate_tokens(chunk.delta_content))
                await self._consume(ctx, meter, "output_tokens", estimate_tokens(chunk.delta_reasoning))
                await self._consume_cost(ctx, meter, chunk.usage or {})
            yield chunk

    async def wrap_tool_call(
        self, ctx: RunContext, call: ToolCall, call_next: Callable[[], Awaitable[ToolResult]]
    ) -> ToolResult:
        meter = self._meter(ctx)
        if meter.limits.enabled:
            try:
                await self._consume(ctx, meter, "tool_calls", 1)
                if call.name == "task":
                    await self._consume(ctx, meter, "subagent_calls", 1)
                if _is_rag_call(call.name):
                    await self._consume(ctx, meter, "rag_calls", 1)
            except BudgetExceeded as exc:
                await record_run_event(ctx, "budget_blocked", exc.payload() | {"tool_name": call.name})
                return ToolResult(
                    tool_call_id=call.id,
                    is_error=True,
                    content=f"Budget limit blocked tool call: {exc.limit_name}",
                    meta=exc.payload(),
                )
        return await call_next()

    def _meter(self, ctx: RunContext) -> BudgetMeter:
        meter = ctx.state.get(BUDGET_METER_STATE_KEY)
        if isinstance(meter, BudgetMeter):
            return meter
        policy = ctx.state.get(BUDGET_POLICY_STATE_KEY)
        if not isinstance(policy, BudgetPolicy):
            policy = self.policy
            ctx.state[BUDGET_POLICY_STATE_KEY] = policy
        limits = policy.for_context(ctx) if isinstance(policy, BudgetPolicy) else BudgetLimits()
        meter = BudgetMeter(limits)
        ctx.state[BUDGET_METER_STATE_KEY] = meter
        return meter

    async def _consume(self, ctx: RunContext, meter: BudgetMeter, counter: str, amount: int | float) -> None:
        if amount <= 0:
            return
        try:
            meter.consume(counter, amount)
        except BudgetExceeded as exc:
            await record_run_event(ctx, "budget_blocked", exc.payload() | meter.summary())
            raise
        await record_run_event(ctx, "budget_consumed", {"counter": counter, "amount": amount, **meter.summary()})

    async def _consume_cost(self, ctx: RunContext, meter: BudgetMeter, usage: dict) -> None:
        cost = usage.get("cost_usd")
        if cost in (None, ""):
            return
        try:
            meter.consume("cost_usd", float(cost))
        except BudgetExceeded as exc:
            await record_run_event(ctx, "budget_blocked", exc.payload() | meter.summary())
            raise


def _is_rag_call(name: str) -> bool:
    lowered = (name or "").lower()
    return (
        lowered.startswith("rag_")
        or "__rag" in lowered
        or "ragflow" in lowered
        or lowered.endswith("notice_search")
        or lowered == "notice_search"
    )
