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
from ..messages import Message, Role
from ..run_events import SINK_STATE_KEY
from .result import SubagentResult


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
    def __init__(self, loop_factory, max_steps: int = 4, timeout: float = 60.0):
        self.loop_factory = loop_factory  # (ctx) -> AgentLoop（子助手，无 task；可据 ctx.project 选提示/工具）
        self.max_steps = max_steps
        self.timeout = timeout

    async def run(self, prompt: str, ctx: RunContext) -> SubagentResult:
        loop = self.loop_factory(ctx)
        child_state = {
            key: ctx.state[key]
            for key in (SINK_STATE_KEY, BUDGET_POLICY_STATE_KEY, BUDGET_METER_STATE_KEY)
            if key in ctx.state
        }
        sub_ctx = ctx.model_copy(update={"run_id": str(uuid.uuid4()), "state": child_state})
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
