from __future__ import annotations

import asyncio

from app.memory.security import dedupe_key, memory_requires_review, scan_memory_content
from vango_harness.context import RunContext
from vango_harness.messages import ToolResult
from vango_harness.tools.base import ToolMetadata


class RememberTool:
    name = "remember"
    metadata = ToolMetadata(
        risk_level="medium",
        data_domains=("memory.user",),
        side_effect="write",
        requires_approval=False,
        audit_level="high",
        sandbox_profile="workspace_rw",
        network_access="none",
    )
    description = (
        "Save a long-term user memory only when the user explicitly asks to remember a fact, "
        "preference, or future instruction. Do not use this for automatic skill learning."
    )
    parameters = {
        "type": "object",
        "properties": {
            "content": {"type": "string", "description": "Self-contained memory content."},
            "name": {"type": "string", "description": "Short stable key; same key updates the memory."},
            "type": {
                "type": "string",
                "enum": ["user", "feedback", "project", "reference"],
                "description": "Memory type. Defaults to user.",
            },
            "sensitivity": {
                "type": "string",
                "enum": ["public", "internal", "sensitive", "restricted"],
                "description": "Sensitivity label. Defaults to internal.",
            },
            "ttl_days": {"type": "integer", "minimum": 1, "description": "Optional retention TTL in days."},
        },
        "required": ["content"],
    }

    def __init__(self, repo, embedding):
        self.repo = repo
        self.embedding = embedding

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        content = (args.get("content") or "").strip()
        if not content:
            return ToolResult(tool_call_id="", is_error=True, content="missing memory content")
        name = (args.get("name") or "").strip() or content[:24].strip()
        mtype = args.get("type") or "user"
        sensitivity = args.get("sensitivity") or "internal"
        ttl_days = args.get("ttl_days")
        profile_key = ctx.state.get("agent_profile") or ctx.state.get("profile_key")
        scan = scan_memory_content(content)
        untrusted_source = bool(ctx.state.get("memory_block_untrusted") or ctx.state.get("rag_untrusted_evidence"))
        requires_review = memory_requires_review(sensitivity, scan, untrusted_source=untrusted_source)
        status = "pending_review" if requires_review else "approved"
        method = self.repo.propose if requires_review else self.repo.add
        try:
            safe_content = str(scan.get("sanitized_content") or content)
            emb = (await self.embedding.embed([safe_content]))[0]
            await asyncio.to_thread(
                method,
                ctx.identity.user_id,
                ctx.project,
                mtype,
                name,
                safe_content,
                emb,
                tenant_id=ctx.tenant_id,
                profile_key=profile_key,
                sensitivity=sensitivity,
                ttl_days=ttl_days,
                source_run_id=ctx.run_id,
                creator_user_id=ctx.identity.user_id,
                approved_by=ctx.identity.user_id if status == "approved" else None,
                provenance={
                    "source": "explicit_remember_tool",
                    "thread_id": ctx.thread_id,
                    "request_id": ctx.request_id,
                    "trace_id": ctx.trace_id,
                    "profile_key": profile_key,
                    "automatic": False,
                    "review_required_reason": "sensitivity_or_threat" if requires_review else None,
                },
                embedding_version="legacy",
                dedupe_key=dedupe_key(ctx.tenant_id or "default", ctx.identity.user_id, ctx.project, profile_key, safe_content),
                threat_scan=scan,
            )
        except Exception as e:
            return ToolResult(tool_call_id="", is_error=True, content=f"save memory failed: {type(e).__name__}: {e}")
        return ToolResult(
            tool_call_id="",
            content=f"memory {status}: {name}",
            meta={
                "remembered": name,
                "status": status,
                "profile_key": profile_key,
                "sensitivity": sensitivity,
                "review_required": requires_review,
                "threat_finding_count": scan.get("finding_count", 0),
                "content_included": False,
            },
        )
