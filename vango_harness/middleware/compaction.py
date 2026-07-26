"""轻量 compaction（microcompact）：上下文超阈值时，折叠较旧的工具结果以节省窗口。

零模型成本（不调 LLM 摘要）：只把旧的 TOOL 消息正文换成占位，保留 tool_call/tool_result 配对
（不删消息 → 不会产生悬空 tool_call 致 400）与最近 K 条工具结果。单次工具结果大、多轮最快撞窗口时，
这是最高频、最便宜的收益。模型摘要档（调 LLM）后续再上。
"""
from __future__ import annotations

from ..context import RunContext
from ..models.base import ModelRequest
from ..messages import Role
from ..token import estimate_messages_tokens
from .base import Middleware

_COMPACTED = "（旧工具结果已折叠以节省上下文；如需详情请重新查询）"


class CompactionMiddleware(Middleware):
    def __init__(self, max_input_tokens: int = 24000, keep_recent_tools: int = 3):
        self.max_input_tokens = max_input_tokens
        self.keep_recent_tools = keep_recent_tools

    async def before_model(self, ctx: RunContext, req: ModelRequest):
        if estimate_messages_tokens(req.messages) <= self.max_input_tokens:
            return None
        # 本回合活跃证据不折：最后一条含 tool_calls 的 assistant 之后的 TOOL 是模型这步正要用的
        last_active = max(
            (i for i, m in enumerate(req.messages) if m.role == Role.ASSISTANT and m.tool_calls),
            default=len(req.messages),
        )
        # 可折叠候选：旧的、未折叠的、非 activate_skill（技能指引）的 TOOL 消息
        tool_idxs = [i for i, m in enumerate(req.messages)
                     if m.role == Role.TOOL and m.content != _COMPACTED and m.name != "activate_skill"]
        k = self.keep_recent_tools
        recent = set(tool_idxs[-k:]) if k > 0 else set()  # k<=0 时不保留（避免 [:-0] 退化为全保留）
        fold = [i for i in tool_idxs if i < last_active and i not in recent]
        for i in fold:
            req.messages[i].content = _COMPACTED  # 保留 tool_call_id/name，仅缩正文
        if fold:
            ctx.state["compacted"] = ctx.state.get("compacted", 0) + len(fold)
        return None
