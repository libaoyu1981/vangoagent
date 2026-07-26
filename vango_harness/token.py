"""粗略 token 估算（用于 compaction 阈值触发，非精确计费）。

中文约 1 token/1.6 字、英文约 1/4 字；混合按 /2 折中，偏保守（宁可早压不晚压）。
provider 真实 usage 可作锚点（openai_compat 已读），此处仅做无依赖的快速估算。
"""
from __future__ import annotations

import json


def estimate_tokens(text: str | None) -> int:
    if not text:
        return 0
    return max(1, len(text) // 2)


def estimate_messages_tokens(messages: list) -> int:
    total = 0
    for m in messages:
        total += estimate_tokens(getattr(m, "content", None)) + 4  # 每条结构开销
        for tc in getattr(m, "tool_calls", None) or []:
            total += estimate_tokens(tc.name) + estimate_tokens(json.dumps(tc.arguments, ensure_ascii=False))
    return total
