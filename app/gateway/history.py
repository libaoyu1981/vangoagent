"""会话历史 → Message 列表（纯函数，便于单测；从 main 抽出避免依赖网关重型初始化）。"""
from __future__ import annotations

from vango_harness.messages import Message, Role

MAX_HISTORY_MSGS = 24
MAX_HISTORY_CHARS = 8000


def history_to_messages(history: list[dict], *, max_msgs: int = MAX_HISTORY_MSGS,
                        max_chars: int = MAX_HISTORY_CHARS) -> list[Message]:
    """按预算从尾部保留最近若干轮；system 由中间件单独注入；保证首条为 user（否则上游 400）。"""
    msgs = [Message(role=Role(h["role"]), content=h["content"])
            for h in history if h.get("role") in ("user", "assistant") and h.get("content")]
    kept, chars = [], 0
    for m in reversed(msgs):
        c = len(m.content or "")
        if kept and (len(kept) >= max_msgs or chars + c > max_chars):
            break
        kept.append(m)
        chars += c
    result = list(reversed(kept))
    while result and result[0].role == Role.ASSISTANT:  # 首条须为 user，否则多数后端 400
        result.pop(0)
    return result
