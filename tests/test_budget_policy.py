from __future__ import annotations

import asyncio

import pytest

from vango_harness.budget import BUDGET_METER_STATE_KEY, BUDGET_POLICY_STATE_KEY, BudgetExceeded, BudgetMeter, BudgetPolicy
from vango_harness.context import Identity, RunContext
from vango_harness.messages import Event, Message, Role, ToolCall, ToolResult
from vango_harness.middleware.budget import BudgetMiddleware
from vango_harness.models.base import ModelRequest
from vango_harness.run_events import SINK_STATE_KEY
from vango_harness.subagents.executor import SubagentExecutor


def _ctx() -> RunContext:
    return RunContext(run_id="r", thread_id="t", identity=Identity(user_id="u"), project="biao", tenant_id="tenant-a")


def test_budget_blocks_second_model_call():
    policy = BudgetPolicy.from_config({"max_model_calls_per_run": 1, "max_input_tokens_per_run": 1000})
    mw = BudgetMiddleware(policy)
    ctx = _ctx()
    req = ModelRequest(model="m", messages=[Message(role=Role.USER, content="hello")])

    asyncio.run(mw.before_agent(ctx, [Message(role=Role.USER, content="hello")]))
    asyncio.run(mw.before_model(ctx, req))
    with pytest.raises(BudgetExceeded) as exc:
        asyncio.run(mw.before_model(ctx, req))

    assert exc.value.limit_name == "model_calls"


def test_budget_blocks_tool_and_rag_calls_without_executing_next():
    policy = BudgetPolicy.from_config({"max_tool_calls_per_run": 1, "max_rag_calls_per_run": 0})
    mw = BudgetMiddleware(policy)
    ctx = _ctx()

    async def call_next():
        raise AssertionError("tool should be blocked before execution")

    first = asyncio.run(mw.wrap_tool_call(ctx, ToolCall(id="1", name="ordinary", arguments={}), lambda: _ok()))
    blocked = asyncio.run(mw.wrap_tool_call(ctx, ToolCall(id="2", name="ordinary", arguments={}), call_next))
    rag_blocked = asyncio.run(mw.wrap_tool_call(_ctx(), ToolCall(id="3", name="notice_search", arguments={}), call_next))

    assert first.is_error is False
    assert blocked.is_error is True
    assert blocked.meta["limit_name"] == "tool_calls"
    assert rag_blocked.is_error is True
    assert rag_blocked.meta["limit_name"] == "rag_calls"


def test_budget_kill_switch_fails_closed():
    mw = BudgetMiddleware(BudgetPolicy.from_config({"kill_switch": True}))

    with pytest.raises(BudgetExceeded) as exc:
        asyncio.run(mw.before_agent(_ctx(), []))

    assert exc.value.limit_name == "kill_switch"


def test_subagent_inherits_budget_and_trace_but_not_unrelated_state():
    parent = _ctx()
    policy = BudgetPolicy.from_config({"max_subagent_calls_per_run": 1})
    meter = BudgetMeter(policy.for_context(parent))
    parent.state[BUDGET_POLICY_STATE_KEY] = policy
    parent.state[BUDGET_METER_STATE_KEY] = meter
    parent.state[SINK_STATE_KEY] = object()
    parent.state["should_not_leak"] = "x"
    captured: dict = {}

    class _Loop:
        async def run(self, ctx, messages):
            captured["ctx"] = ctx
            yield Event(type="final", data={"content": "done"})

    executor = SubagentExecutor(lambda ctx: _Loop())

    result = asyncio.run(executor.run("work", parent))

    child = captured["ctx"]
    assert result.status == "completed"
    assert child.state[BUDGET_METER_STATE_KEY] is meter
    assert child.state[BUDGET_POLICY_STATE_KEY] is policy
    assert child.state[SINK_STATE_KEY] is parent.state[SINK_STATE_KEY]
    assert "should_not_leak" not in child.state


async def _ok() -> ToolResult:
    return ToolResult(tool_call_id="", content="ok")
