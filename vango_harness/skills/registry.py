from __future__ import annotations

from typing import Any

from ..context import RunContext
from .parser import Skill

def _identity_permissions(ctx: RunContext) -> set[str]:
    return {str(permission) for permission in (ctx.identity.permissions or [])}


def _identity_roles(ctx: RunContext) -> set[str]:
    return {str(role) for role in (ctx.identity.roles or [])}


def _has_permission(ctx: RunContext, codes: list[str] | tuple[str, ...]) -> bool:
    if not codes:
        return True
    if _identity_roles(ctx) & {"admin", "super_admin"}:
        return True
    perms = _identity_permissions(ctx)
    return "*" in perms or any(code in perms for code in codes)


def _profile_key(ctx: RunContext) -> str | None:
    value = ctx.state.get("agent_profile") or ctx.state.get("profile_key")
    return str(value) if value else None


def _project_matches(ctx: RunContext, skill: Skill) -> bool:
    project = (skill.project or "all").strip()
    if project in {"all", "global", "system"}:
        return True
    return project == ctx.project


def _profile_matches(ctx: RunContext, skill: Skill) -> bool:
    if skill.scope != "profile":
        return True
    profiles = skill.activation.get("profiles") if isinstance(skill.activation, dict) else None
    if not profiles:
        return True
    current = _profile_key(ctx)
    return bool(current and current in {str(item) for item in profiles})


def _tool_intersection_ok(ctx: RunContext, skill: Skill) -> bool:
    if skill.context_policy.tool_optional:
        return True
    if skill.allowed_tools is None:
        return True
    allowed = ctx.state.get("allowed_tools")
    if allowed is None:
        return True
    allowed_set = set(allowed)
    return bool([tool for tool in skill.allowed_tools if tool in allowed_set])


def activation_denial_reason(ctx: RunContext, store: Any, skill: Skill | None) -> str | None:
    if skill is None:
        return "unknown_skill"
    if not getattr(skill, "enabled", True):
        return "skill_disabled"
    if getattr(skill, "disabled_reason", None):
        return str(skill.disabled_reason)
    if hasattr(store, "package_enabled") and not store.package_enabled(getattr(skill, "package", None)):
        reason = store.package_disabled_reason(getattr(skill, "package", None))
        return reason or "package_disabled"
    if not _project_matches(ctx, skill):
        return "project_mismatch"
    if not _profile_matches(ctx, skill):
        return "profile_mismatch"
    if not _has_permission(ctx, getattr(skill, "permission_codes", []) or []):
        return "missing_skill_permission"
    if not _tool_intersection_ok(ctx, skill):
        return "no_allowed_tool_intersection"
    return None


def is_skill_activatable(ctx: RunContext, store: Any, skill: Skill | None) -> bool:
    return activation_denial_reason(ctx, store, skill) is None


def visible_skills(ctx: RunContext, store: Any) -> list[Skill]:
    return [skill for skill in store.list() if is_skill_activatable(ctx, store, skill)]


def apply_skill_to_context(ctx: RunContext, skill: Skill) -> None:
    ctx.state["active_skill"] = skill.name
    ctx.state["skill_version"] = skill.version
    ctx.state["skill_package"] = skill.package
    ctx.state["skill_source"] = skill.source
    if skill.context_policy.inject_body:
        ctx.state["skill_body"] = skill.body
    else:
        ctx.state.pop("skill_body", None)
    if skill.allowed_tools is not None:
        cur = ctx.state.get("allowed_tools")
        if cur is None:
            ctx.state["allowed_tools"] = list(skill.allowed_tools)
        else:
            ctx.state["allowed_tools"] = [
                tool for tool in cur if tool in skill.allowed_tools
            ]
