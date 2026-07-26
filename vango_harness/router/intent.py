"""意图打标（通用机制）。

按调用方传入的关键词表给问题打标，结论写入 ctx.state['intent']，**仅供审计/观测**，
不参与工具/技能选择等任何决策。关键词表属于项目层（各业务自带词表），内核只提供匹配机制——
故不在此硬编码任何业务词汇。
"""
from __future__ import annotations

from ..context import RunContext


def route(ctx: RunContext, question: str, keywords: dict[str, list[str]] | None = None,
          default: str = "general") -> str:
    """按 keywords（{intent: [词,...]}）首个命中给问题打标；都不中则用 default。仅写 ctx.state['intent']。"""
    for intent, kws in (keywords or {}).items():
        if any(k in question for k in kws):
            ctx.state["intent"] = intent
            return intent
    ctx.state["intent"] = default
    return default
