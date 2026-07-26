"""澄清即中断 —— 治理弱场景关键。【P1 接入，P0 占位】

当模型调用内置 ask_clarification 工具时，拦截并以 Command(goto_end) 结束本轮，
把澄清问题抛回用户，绝不在口径/字段不明时臆断。
"""
from __future__ import annotations

from ..command import Command
from ..context import RunContext
from ..messages import ToolCall, ToolResult
from .base import Middleware

ASK_CLARIFICATION = "ask_clarification"


class ClarificationMiddleware(Middleware):
    async def wrap_tool_call(self, ctx: RunContext, call: ToolCall, call_next):
        if call.name == ASK_CLARIFICATION:
            question = call.arguments.get("question", "请补充更多信息")
            ctx.state["clarification"] = question
            return ToolResult(tool_call_id=call.id, content=question, meta={"clarification": True})
        return await call_next()

    async def after_model(self, ctx: RunContext, resp) -> Command | None:
        if ctx.state.pop("clarification", None):
            return Command(goto_end=True)
        return None
