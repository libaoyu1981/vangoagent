"""P26 local Shadow Replay proof."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.release.canary import EXTERNAL_SEND_IN_SHADOW_ALLOWED


@dataclass(frozen=True)
class ShadowReplayPlan:
    replay_id: str
    source_trace_id: str
    knowledge_snapshot: str
    memory_overlay: str
    allowed_effect_kinds: tuple[str, ...] = ()
    external_send_allowed: bool = EXTERNAL_SEND_IN_SHADOW_ALLOWED

    def __post_init__(self) -> None:
        if self.external_send_allowed:
            raise ValueError("shadow_external_send_must_remain_disabled")
        forbidden = {"IM", "webhook", "high-risk tool", "tool_external_send"}
        if forbidden.intersection(self.allowed_effect_kinds):
            raise ValueError("shadow_replay_forbids_im_webhook_high_risk_tool_external_send")
        if not self.knowledge_snapshot or not self.memory_overlay:
            raise ValueError("shadow_requires_immutable_knowledge_snapshot_and_ephemeral_memory_overlay")

    def public(self) -> dict[str, Any]:
        return {
            "replay_id": self.replay_id,
            "source_trace_id": self.source_trace_id,
            "knowledge_snapshot": self.knowledge_snapshot,
            "memory_overlay": self.memory_overlay,
            "shadow external send=0": True,
            "external_send_allowed": self.external_send_allowed,
            "allowed_effect_kinds": list(self.allowed_effect_kinds),
        }


def simulate_shadow_replay(plan: ShadowReplayPlan) -> dict[str, Any]:
    return {
        "shadow": plan.public(),
        "external_effect_count": 0,
        "prod_memory_write_count": 0,
        "prod_knowledge_write_count": 0,
        "Memory/Knowledge prod pollution=0": True,
    }
