"""逐用户审计 —— append-only + 哈希链防篡改。

一份审计 = 等保 + 可追责 + H3 字段级溯源验收证据（三用途合一）。
repo 在则落库（dev=SQLite，信创期换达梦/金仓）；否则落 console。
tool_trace 含每次工具调用与生成的 SQL/来源 —— 即答案的字段级溯源链。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import datetime

from ..context import RunContext
from ..messages import Message, Role
from ..observability.logging import log_extra
from app.workspaces.state_scope import (
    WORKSPACE_BINDING_REQUIRED,
    require_workspace_state_authority,
    workspace_state_error,
)
from .base import Middleware

logger = logging.getLogger(__name__)


class AuditMiddleware(Middleware):
    # Audit is observational and must close the failure chain after an earlier
    # gate rejects. Ordinary after_agent side effects (for example Memory)
    # remain skipped on that path.
    after_agent_on_error = True

    def __init__(self, repo=None):
        self.repo = repo
        self._last_hash: str = ""  # repo 缺位时的内存兜底（全局单链）

    async def after_agent(self, ctx: RunContext, messages: list[Message]):
        # 本轮问题用网关写入的锚点（回灌后 messages 含多轮、且循环内可能 append nudge，不能取首/末 USER）
        question = ctx.state.get("current_message") or next(
            (m.content for m in messages if m.role == Role.USER and m.content), "")
        answer = next((m.content for m in reversed(messages) if m.role == Role.ASSISTANT and m.content), "")
        answer_hash = hashlib.sha256((answer or "").encode("utf-8")).hexdigest()
        # 规范化预映像 body：哈希的输入，原样落库供 verify_chain 重算（无需反向重建）
        fields = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "tenant_id": ctx.tenant_id, "tenant": ctx.tenant.model_dump(),
            "run_id": ctx.run_id, "thread_id": ctx.thread_id,
            "user": ctx.identity.user_id, "channel_user": ctx.identity.channel_user_id,
            "roles": ctx.identity.roles, "permissions": ctx.identity.permissions, "project": ctx.project,
            "agent_profile": ctx.state.get("agent_profile"),
            "profile_model": ctx.state.get("profile_model"),
            "intent": ctx.state.get("intent"),
            "question": question, "answer_preview": (answer or "")[:200], "answer_hash": answer_hash,
            "tool_trace": ctx.state.get("tool_trace", []),  # 字段级溯源：每次工具调用+生成的 SQL/来源
            "pending_approvals": ctx.state.get("pending_approvals", []),
            "authz_shadow_mismatches": ctx.state.get("authz_shadow_mismatches", []),
        }

        if self.repo is not None:
            authority = ctx.state.get("workspace_state_authority")
            if authority is not None and hasattr(self.repo, "append_audit_workspace"):
                snapshot = require_workspace_state_authority(authority)
                fields["tenant_id"] = snapshot.tenant_id
                fields["project"] = snapshot.project_id
                body = json.dumps(
                    {
                        **fields,
                        "scope_kind": "workspace",
                        "installation_scope_id": snapshot.installation_scope_id,
                        "tenant_id": snapshot.tenant_id,
                        "workspace_id": snapshot.workspace_id,
                        "profile_key": snapshot.profile_key,
                        "agent_instance_id": snapshot.agent_instance_id,
                        "workspace_version": snapshot.workspace_version,
                        "agent_instance_version": snapshot.agent_instance_version,
                        "hash_version": "workspace-audit-v2",
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                )
                h = await asyncio.to_thread(
                    self.repo.append_audit_workspace,
                    authority,
                    fields,
                    body,
                )
            elif bool(getattr(self.repo, "require_workspace_binding", False)):
                raise workspace_state_error(WORKSPACE_BINDING_REQUIRED)
            else:
                body = json.dumps(fields, ensure_ascii=False, sort_keys=True)
                # 原子链式落库（读 prev+算 hash+insert 单事务，防并发分叉）+ to_thread（不阻塞事件循环）
                h = await asyncio.to_thread(self.repo.append_audit_chained, fields, body)
        else:
            body = json.dumps(fields, ensure_ascii=False, sort_keys=True)
            prev = self._last_hash  # 内存兜底：读+写之间无 await，原子
            h = hashlib.sha256((body + prev).encode("utf-8")).hexdigest()
            self._last_hash = h
        logger.info(
            "audit appended hash=%s user=%s tools=%s",
            h[:12],
            fields["user"],
            len(fields["tool_trace"]),
            extra=log_extra(ctx, audit_hash=h[:12], audit_user=fields["user"], tool_count=len(fields["tool_trace"])),
        )
