"""中间件契约 + Pipeline 执行器 —— 自建薄循环的心脏。

hook 点：before_agent / before_model / wrap_model_call / wrap_tool_call / after_model / after_agent
- before_* / after_*  顺序串行（任一返回 Command(goto_end) 即中断）
- wrap_*              组成洋葱（列表靠前 = 最外层）

中间件清单逐条移植 DeerFlow 分类法，但全是我们自己的框架中立实现，零 LangChain 债。
"""
from __future__ import annotations

import functools
from typing import AsyncIterator, Awaitable, Callable

from ..command import Command
from ..context import RunContext
from ..messages import Message, ToolCall, ToolResult
from ..models.base import ChatChunk, ChatResponse, ModelRequest


class Middleware:
    """默认全透传，具体中间件按需覆写。"""

    async def before_agent(self, ctx: RunContext, messages: list[Message]) -> Command | None:
        return None

    async def before_model(self, ctx: RunContext, req: ModelRequest) -> Command | None:
        return None

    async def wrap_model_call(
        self, ctx: RunContext, req: ModelRequest, call_next: Callable[[], Awaitable[ChatResponse]]
    ) -> ChatResponse:
        return await call_next()

    async def wrap_model_stream(
        self, ctx: RunContext, req: ModelRequest, call_next: Callable[[], AsyncIterator[ChatChunk]]
    ) -> AsyncIterator[ChatChunk]:
        async for chunk in call_next():
            yield chunk

    async def wrap_tool_call(
        self, ctx: RunContext, call: ToolCall, call_next: Callable[[], Awaitable[ToolResult]]
    ) -> ToolResult:
        return await call_next()

    async def after_model(self, ctx: RunContext, resp: ChatResponse) -> Command | None:
        return None

    async def after_agent(self, ctx: RunContext, messages: list[Message]) -> None:
        return None


class Pipeline:
    def __init__(self, middlewares: list[Middleware]):
        self.mws = middlewares

    async def before_agent(self, ctx, messages) -> Command | None:
        for mw in self.mws:
            cmd = await mw.before_agent(ctx, messages)
            if cmd:
                return cmd
        return None

    async def before_model(self, ctx, req) -> Command | None:
        for mw in self.mws:
            cmd = await mw.before_model(ctx, req)
            if cmd:
                return cmd
        return None

    async def after_model(self, ctx, resp) -> Command | None:
        for mw in self.mws:
            cmd = await mw.after_model(ctx, resp)
            if cmd:
                return cmd
        return None

    async def after_agent(self, ctx, messages) -> None:
        for mw in self.mws:
            await mw.after_agent(ctx, messages)

    async def run_model(self, ctx, req, base_call: Callable[[], Awaitable[ChatResponse]]) -> ChatResponse:
        """非流式洋葱（P1 工具路径用）。"""
        chain = base_call
        for mw in reversed(self.mws):
            chain = functools.partial(mw.wrap_model_call, ctx, req, chain)
        return await chain()

    async def run_model_stream(
        self, ctx, req, base_stream: Callable[[], AsyncIterator[ChatChunk]]
    ) -> AsyncIterator[ChatChunk]:
        chain = base_stream
        for mw in reversed(self.mws):
            chain = functools.partial(mw.wrap_model_stream, ctx, req, chain)
        async for chunk in chain():
            yield chunk

    async def run_tool(self, ctx, call: ToolCall, base_invoke: Callable[[], Awaitable[ToolResult]]) -> ToolResult:
        chain = base_invoke
        for mw in reversed(self.mws):
            chain = functools.partial(mw.wrap_tool_call, ctx, call, chain)
        return await chain()
