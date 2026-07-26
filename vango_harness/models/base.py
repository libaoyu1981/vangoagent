"""模型层协议。信创期新增 mindie_provider 只是再实现一个 ChatModel，不动上层。"""
from __future__ import annotations

from typing import AsyncIterator, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from ..messages import Message


class ModelRequest(BaseModel):
    messages: list[Message]
    tools: list[dict] | None = None
    model: str | None = None
    extra: dict = Field(default_factory=dict)
    meta: dict = Field(default_factory=dict)


class ToolCallDelta(BaseModel):
    index: int = 0
    id: str | None = None
    name: str | None = None
    arguments: str | None = None  # 分片，按 index 拼接


class ChatChunk(BaseModel):
    delta_content: str | None = None
    delta_reasoning: str | None = None  # 思考内容（reasoning 模型，如 GLM-5.2 的 reasoning_content）；仅展示，不入历史
    tool_call_deltas: list[ToolCallDelta] = Field(default_factory=list)
    finish_reason: str | None = None
    usage: dict = Field(default_factory=dict)


class ChatResponse(BaseModel):
    message: Message
    usage: dict = Field(default_factory=dict)
    finish_reason: str | None = None


@runtime_checkable
class ChatModel(Protocol):
    name: str

    def stream(self, req: ModelRequest) -> AsyncIterator[ChatChunk]:
        """流式：逐块产出（P0 SSE 路径）。"""
        ...

    async def complete(self, req: ModelRequest) -> ChatResponse:
        """非流式：一次性返回（P1 工具调用解析走此路径）。"""
        ...
