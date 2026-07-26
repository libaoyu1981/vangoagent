"""task 内置工具：把复杂问题拆成独立子问题，交给子助手处理。

lead 在一条消息里可发起多个 task（由循环并发执行 → 并行子助手）。
子助手不含 task → 单层、无递归。
"""
from __future__ import annotations

from ...context import RunContext
from ...messages import ToolResult
from ...subagents.executor import SubagentExecutor
from ..base import ToolMetadata


class TaskTool:
    name = "task"
    metadata = ToolMetadata(
        risk_level="medium",
        data_domains=("runtime.subagent",),
        side_effect="read",
        audit_level="standard",
        sandbox_profile="high_risk_isolated",
        network_access="none",
    )
    description = (
        "把一个复杂问题拆成独立子问题并交给子助手处理。每次调用处理一个聚焦的子任务；"
        "可在同一条消息里发起多个 task 让子助手并行（如分别统计多个地区、或先检索再统计）。"
        "用于多步/对比/联合类问题；子助手会用数据工具查证后返回该子问题的答案。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "description": {"type": "string", "description": "子任务简述（一句话）"},
            "prompt": {"type": "string", "description": "交给子助手的完整子问题（自包含、可独立完成）"},
        },
        "required": ["prompt"],
    }

    def __init__(self, executor: SubagentExecutor):
        self.executor = executor

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        prompt = (args.get("prompt") or "").strip()
        if not prompt:
            return ToolResult(tool_call_id="", content="缺少 prompt", is_error=True)
        res = await self.executor.run(prompt, ctx)
        footer = f"\n\n（子任务 {res.duration_ms}ms · {res.tool_count} 次工具 · {res.status}）"
        return ToolResult(
            tool_call_id="",
            content=res.answer + footer,
            is_error=(res.status != "completed"),  # timeout 也算异常，让 lead 知道结果不完整
            meta={"subagent": True, "desc": args.get("description"), "sub_trace": res.tool_trace,
                  "duration_ms": res.duration_ms, "tool_count": res.tool_count,
                  "status": res.status, "error_type": res.error_type},
        )
