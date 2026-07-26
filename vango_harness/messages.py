"""核心数据契约：消息、工具调用、工具结果、SSE 事件。"""
from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class Role(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"
    SYSTEM = "system"


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict = Field(default_factory=dict)


class ToolResult(BaseModel):
    tool_call_id: str
    content: str
    is_error: bool = False
    # ★ 证据回填：生成的 SQL / 命中表字段 / 来源文件 / 置信度 —— 审计与溯源取此
    meta: dict = Field(default_factory=dict)


class Message(BaseModel):
    role: Role
    content: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_call_id: str | None = None  # role=TOOL 时回指
    name: str | None = None


class Event(BaseModel):
    """流式给前端（H5）的事件。"""
    type: str  # token | tool_start | tool_end | message | clarification | error | final
    data: dict = Field(default_factory=dict)
