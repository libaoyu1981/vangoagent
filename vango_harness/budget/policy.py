from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any

from vango_harness.context import RunContext

BUDGET_POLICY_STATE_KEY = "budget_policy"


@dataclass(frozen=True)
class BudgetLimits:
    enabled: bool = True
    kill_switch: bool = False
    max_steps_per_run: int | None = 12
    max_model_calls_per_run: int | None = 12
    max_tool_calls_per_run: int | None = 32
    max_subagent_calls_per_run: int | None = 4
    max_rag_calls_per_run: int | None = 12
    max_input_tokens_per_run: int | None = 120000
    max_output_tokens_per_run: int | None = 40000
    max_total_tokens_per_run: int | None = 160000
    max_cost_usd_per_run: float | None = None

    def merge(self, raw: dict[str, Any] | None) -> "BudgetLimits":
        if not raw:
            return self
        fields = set(self.__dataclass_fields__)  # type: ignore[attr-defined]
        return replace(self, **{key: raw[key] for key in raw if key in fields})

    def to_dict(self) -> dict:
        return asdict(self)


class BudgetPolicy:
    def __init__(
        self,
        defaults: BudgetLimits | None = None,
        *,
        tenants: dict[str, dict[str, Any]] | None = None,
        projects: dict[str, dict[str, Any]] | None = None,
        profiles: dict[str, dict[str, Any]] | None = None,
    ):
        self.defaults = defaults or BudgetLimits()
        self.tenants = tenants or {}
        self.projects = projects or {}
        self.profiles = profiles or {}

    @classmethod
    def from_config(cls, config: dict[str, Any] | None) -> "BudgetPolicy":
        raw = dict(config or {})
        if "budget" in raw and isinstance(raw.get("budget"), dict):
            raw = dict(raw["budget"])
        defaults = BudgetLimits().merge(raw)
        return cls(
            defaults,
            tenants=dict(raw.get("tenants") or {}),
            projects=dict(raw.get("projects") or {}),
            profiles=dict(raw.get("profiles") or {}),
        )

    def for_context(self, ctx: RunContext) -> BudgetLimits:
        limits = self.defaults
        limits = limits.merge(self.tenants.get(ctx.tenant_id or "default"))
        limits = limits.merge(self.projects.get(ctx.project))
        profile = ctx.state.get("agent_profile") or ctx.state.get("profile_key")
        if profile:
            limits = limits.merge(self.profiles.get(str(profile)))
        return limits

    def to_dict(self) -> dict:
        return {
            "defaults": self.defaults.to_dict(),
            "tenants": self.tenants,
            "projects": self.projects,
            "profiles": self.profiles,
        }
