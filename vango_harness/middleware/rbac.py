"""RBAC 门（Casbin）—— 强制点①：工具/Skill 可达性。

before_agent 算出本用户可用工具集（供 ToolRegistry.schemas_for 过滤，模型只看得到有权的工具）；
wrap_tool_call 调用前再校验一次（纵深，防越权直呼）。
强制点②知识库密级、③表/列/行(RLS) 在工具内部按 ctx.identity.attrs 强制（见各 tool）。
"""
from __future__ import annotations

from ..context import RunContext
from ..messages import ToolCall, ToolResult
from .base import Middleware


class RBACMiddleware(Middleware):
    def __init__(
        self,
        enforcer=None,
        all_tools: list[str] | None = None,
        tool_permissions: dict[str, list[str]] | None = None,
        source: str = "legacy_csv",
        fail_closed_without_permissions: bool = True,
    ):
        self.enforcer = enforcer  # casbin.Enforcer；None → 全放行（无鉴权部署）
        self.all_tools = all_tools or []
        self.tool_permissions = tool_permissions or {}
        self.source = source
        self.fail_closed_without_permissions = fail_closed_without_permissions

    def _legacy_allowed(self, ctx: RunContext, tool_name: str) -> bool:
        if self.enforcer is None:
            return True
        # 按 identity.roles enforce（角色来自 yudao 权限快照；不再依赖本地 g 用户→角色映射）
        roles = ctx.identity.roles or ["anonymous"]
        return any(
            self.enforcer.enforce(role, ctx.project, f"tool:{tool_name}", "use") for role in roles
        )

    def _permission_allowed(self, ctx: RunContext, tool_name: str) -> bool:
        required = self._required_permissions_for_context(ctx, tool_name)
        if required is None:
            return not self.fail_closed_without_permissions
        if not required:
            return True
        roles = {str(role) for role in (ctx.identity.roles or [])}
        if roles & {"admin", "super_admin"}:
            return True
        permissions = set(ctx.identity.permissions or [])
        return "*" in permissions or any(p in permissions for p in required)

    def _tool_projects(self, tool_name: str) -> set[str]:
        projects: set[str] = set()
        for code in self.tool_permissions.get(tool_name) or []:
            parts = str(code).split(":")
            if len(parts) >= 3 and parts[0] == "agent" and parts[1]:
                projects.add(parts[1])
        return projects

    def _required_permissions_for_context(self, ctx: RunContext, tool_name: str) -> list[str] | None:
        required = self.tool_permissions.get(tool_name)
        if required is None:
            return None
        filtered: list[str] = []
        for code in required:
            parts = str(code).split(":")
            if len(parts) >= 3 and parts[0] == "agent":
                project = parts[1]
                if project in {ctx.project, "*", "all", "global", "system"}:
                    filtered.append(code)
            else:
                filtered.append(code)
        return filtered

    def _project_allowed(self, ctx: RunContext, tool_name: str) -> bool:
        projects = self._tool_projects(tool_name)
        if not projects:
            return True
        if projects & {"*", "all", "global", "system"}:
            return True
        return ctx.project in projects

    def _record_project_denial(self, ctx: RunContext, tool_name: str) -> None:
        ctx.state.setdefault("authz_project_denials", []).append(
            {
                "tool": tool_name,
                "project": ctx.project,
                "tool_projects": sorted(self._tool_projects(tool_name)),
                "required_permissions": self._required_permissions_for_context(ctx, tool_name),
            }
        )

    def _record_shadow_mismatch(
        self, ctx: RunContext, tool_name: str, legacy: bool, by_permission: bool
    ) -> None:
        if legacy == by_permission:
            return
        ctx.state.setdefault("authz_shadow_mismatches", []).append(
            {
                "tool": tool_name,
                "legacy_allowed": legacy,
                "permission_allowed": by_permission,
                "required_permissions": self._required_permissions_for_context(ctx, tool_name),
                "user_permissions": list(ctx.identity.permissions or []),
            }
        )

    def _allowed(self, ctx: RunContext, tool_name: str) -> bool:
        if not self._project_allowed(ctx, tool_name):
            self._record_project_denial(ctx, tool_name)
            return False
        legacy = self._legacy_allowed(ctx, tool_name)
        by_permission = self._permission_allowed(ctx, tool_name)
        if self.source in ("shadow", "shadow_permissions"):
            self._record_shadow_mismatch(ctx, tool_name, legacy, by_permission)
            return legacy
        if self.source in ("yudao_permissions", "permissions"):
            return by_permission
        if self.source == "both":
            return legacy and by_permission
        if self.source == "either":
            return legacy or by_permission
        return legacy

    def is_allowed(self, ctx: RunContext, tool_name: str) -> bool:
        return self._allowed(ctx, tool_name)

    async def before_agent(self, ctx: RunContext, messages):
        ctx.state["allowed_tools"] = [t for t in self.all_tools if self._allowed(ctx, t)]
        return None

    async def wrap_tool_call(self, ctx: RunContext, call: ToolCall, call_next):
        if not self._allowed(ctx, call.name):
            required = self._required_permissions_for_context(ctx, call.name)
            project_denied = not self._project_allowed(ctx, call.name)
            return ToolResult(
                tool_call_id=call.id,
                content=f"拒绝：用户 {ctx.identity.user_id} 无权调用工具 {call.name}",
                is_error=True,
                meta={
                    "rbac_denied": call.name,
                    "required_permissions": required,
                    "authz_source": self.source,
                    "project_denied": project_denied,
                    "project": ctx.project,
                    "tool_projects": sorted(self._tool_projects(call.name)),
                },
            )
        return await call_next()
