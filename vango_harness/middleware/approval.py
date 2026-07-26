"""Approval middleware for high-risk tools."""
from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Any

from vango_harness.context import RunContext
from vango_harness.messages import ToolCall, ToolResult
from vango_harness.run_events import record_run_event
from vango_harness.tools.base import get_tool_metadata

from .base import Middleware


def _fallback_idempotency_key(ctx: RunContext, call: ToolCall) -> str:
    body = json.dumps(
        {
            "tenant_id": ctx.tenant_id,
            "project": ctx.project,
            "tool_name": call.name,
            "arguments": call.arguments,
        },
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class ApprovalMiddleware(Middleware):
    def __init__(self, repo, registry):
        self.repo = repo
        self.registry = registry

    async def wrap_tool_call(self, ctx: RunContext, call: ToolCall, call_next):
        tool = self.registry.get(call.name)
        meta = get_tool_metadata(tool)
        if not meta.requires_approval:
            return await call_next()

        prepare = getattr(tool, "prepare_approval", None)
        if prepare is None:
            return ToolResult(
                tool_call_id=call.id,
                content=f"工具 {call.name} 需要审批，但未实现审批草稿生成，已拒绝执行。",
                is_error=True,
                meta={"approval_error": "prepare_approval_missing", "intent": "approval_failed"},
            )

        draft = await prepare(call.arguments, ctx)
        if not draft:
            return ToolResult(
                tool_call_id=call.id,
                content="未能生成审批草稿，未执行写入。",
                is_error=True,
                meta={"approval_error": "empty_draft", "intent": "approval_failed"},
            )
        if draft.get("blocked"):
            return ToolResult(
                tool_call_id=call.id,
                content=draft.get("message") or "审批前置校验未通过，未执行写入。",
                is_error=True,
                meta={"intent": "record_plan_rejected", "approval_blocked": True, **(draft.get("preview") or {})},
            )

        idempotency_key = draft.get("idempotency_key") or _fallback_idempotency_key(ctx, call)
        try:
            row = await asyncio.to_thread(
                self.repo.create_or_get,
                ctx,
                call,
                idempotency_key=idempotency_key,
                draft=draft,
            )
        except Exception as exc:
            code = getattr(exc, "code", None)
            if not code:
                raise
            return ToolResult(
                tool_call_id=call.id,
                content="Approval request rejected by safety gate; no tool execution occurred.",
                is_error=True,
                meta={"approval_error": code, "intent": "approval_failed"},
            )
        payload = _approval_payload(row, meta=meta.__dict__)
        await record_run_event(ctx, "approval_requested", payload)
        ctx.state.setdefault("pending_approvals", []).append(payload)

        preview = row.get("draft", {}).get("preview") or {}
        content = row.get("draft", {}).get("message") or "已生成审批请求，等待人工确认；当前尚未写入业务表。"
        return ToolResult(
            tool_call_id=call.id,
            content=content,
            meta={
                "intent": "approval_requested",
                "approval_requested": True,
                "approval_id": row["approval_id"],
                "approval_status": row["status"],
                "idempotency_key": row["idempotency_key"],
                "tool_name": row["tool_name"],
                "preview": preview,
                **preview,
            },
        )


def _approval_payload(row: dict[str, Any], *, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    draft = row.get("draft") or {}
    return {
        "approval_id": row["approval_id"],
        "status": row["status"],
        "tool_name": row["tool_name"],
        "tool_call_id": row.get("tool_call_id"),
        "idempotency_key": row["idempotency_key"],
        "project": row["project"],
        "user_id": row["user_id"],
        "preview": draft.get("preview") or {},
        "metadata": meta or {},
    }
