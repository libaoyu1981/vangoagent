from __future__ import annotations

from ...context import RunContext
from ...messages import ToolResult
from ...skills.registry import (
    activation_denial_reason,
    apply_skill_to_context,
    is_skill_activatable,
    visible_skills,
)
from ..base import ToolMetadata


class ActivateSkillTool:
    name = "activate_skill"
    metadata = ToolMetadata(
        risk_level="low",
        data_domains=("runtime.skill",),
        side_effect="none",
        audit_level="standard",
        sandbox_profile="none",
        network_access="none",
    )
    description = "Activate one currently available skill and apply its instruction/body to this run."
    parameters = {
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "Skill name to activate. The available set is request-scoped.",
            }
        },
        "required": ["name"],
    }

    def __init__(self, store):
        self.store = store

    def schema_for(self, ctx: RunContext) -> dict | None:
        skills = visible_skills(ctx, self.store)
        names = [skill.name for skill in skills]
        if not names:
            return None
        description = self.description
        if names:
            description = f"{description} Available skills: {', '.join(names)}."
        parameters = {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "enum": names,
                    "description": "Skill name to activate.",
                }
            },
            "required": ["name"],
        }
        return {"type": "function", "function": {"name": self.name, "description": description, "parameters": parameters}}

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        name = (args.get("name") or "").strip()
        skill = self.store.get(name) if name in self.store.names() else None
        if skill is None or not is_skill_activatable(ctx, self.store, skill):
            available = ", ".join(skill.name for skill in visible_skills(ctx, self.store)) or "none"
            reason = activation_denial_reason(ctx, self.store, skill)
            return ToolResult(
                tool_call_id="",
                is_error=True,
                meta={"skill_activation_denied": True, "reason": reason, "available_skills": available},
                content=f"Skill {name!r} is not available in the current context. Reason: {reason}. Available: {available}",
            )
        apply_skill_to_context(ctx, skill)
        meta = {
            "activated_skill": skill.name,
            "skill_version": skill.version,
            "skill_package": skill.package,
            "skill_source": skill.source,
        }
        return ToolResult(
            tool_call_id="",
            meta=meta,
            content=f"Activated skill {skill.name}. Use the following guidance:\n{skill.body}",
        )
