"""Command —— 中间件向循环发出的控制流信号。"""
from __future__ import annotations

from pydantic import BaseModel

from .messages import Message


class Command(BaseModel):
    goto_end: bool = False                  # 立即结束（澄清中断/护栏拦截）
    messages: list[Message] | None = None   # 改写或追加消息
