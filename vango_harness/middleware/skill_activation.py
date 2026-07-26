from __future__ import annotations

from ..context import RunContext
from ..messages import Message, Role
from ..skills.registry import (
    activation_denial_reason,
    apply_skill_to_context,
    is_skill_activatable,
    visible_skills,
)
from .base import Middleware


class SkillActivationMiddleware(Middleware):
    def __init__(self, store, default_skill: str | None = None):
        self.store = store
        self.default = default_skill

    async def before_agent(self, ctx: RunContext, messages: list[Message]):
        active = self.default
        turn = next((m for m in reversed(messages) if m.role == Role.USER and m.content), None)
        text = (turn.content if turn else None) or ctx.state.get("current_message", "")

        if text.strip().startswith("/"):
            token = text.strip().split()[0][1:]
            if token in self.store.names():
                skill = self.store.get(token)
                if is_skill_activatable(ctx, self.store, skill):
                    active = token
                    if turn:
                        turn.content = turn.content.strip()[len(token) + 1:].lstrip()
                else:
                    ctx.state["skill_activation_warning"] = {
                        "skill": token,
                        "reason": activation_denial_reason(ctx, self.store, skill),
                        "source": "slash",
                    }

        if active:
            skill = self.store.get(active) if active in self.store.names() else None
            if skill and is_skill_activatable(ctx, self.store, skill):
                apply_skill_to_context(ctx, skill)
            else:
                ctx.state["skill_activation_warning"] = {
                    "skill": active,
                    "reason": activation_denial_reason(ctx, self.store, skill),
                    "source": "default" if active == self.default else "activation",
                }

        roster = "; ".join(f"/{s.name}: {s.description[:36]}" for s in visible_skills(ctx, self.store))
        if roster:
            ctx.state["skill_roster"] = roster
        else:
            ctx.state.pop("skill_roster", None)
        return None
