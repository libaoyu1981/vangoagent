"""子 Agent 结果。"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class SubagentResult:
    status: str               # completed | failed | timeout
    answer: str
    tool_trace: list = field(default_factory=list)  # 子助手的工具调用溯源（并入父审计）
    duration_ms: int = 0      # 耗时（可观测：成本/质量）
    tool_count: int = 0       # 子助手调用工具次数
    error_type: str | None = None  # timeout | rbac | model | data | unknown
