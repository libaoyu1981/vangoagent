from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class GatingDecision:
    allowed: bool
    reason: str = ""
    stateless: bool = True


def evaluate_gating(channel: dict[str, Any], event: dict[str, Any], *, payload: dict[str, Any] | None = None) -> GatingDecision:
    spec = dict(channel.get("spec") or {})
    gating = dict(spec.get("gating") or {})
    chat_type = str(event.get("chat_type") or "").lower()
    if _is_dm(chat_type):
        return GatingDecision(True, "dm", stateless=False)

    if chat_type not in {"group", "chat", "supergroup"}:
        return GatingDecision(False, "unsupported_chat_type")

    allowed_chat_hashes = set(gating.get("allowed_chat_hashes") or gating.get("group_allowlist") or [])
    chat_id_hash = str(event.get("chat_id_hash") or "")
    if allowed_chat_hashes and chat_id_hash not in allowed_chat_hashes:
        return GatingDecision(False, "group_not_allowlisted")

    payload = payload or {}
    text = str(payload.get("message") or payload.get("text") or "")
    mentioned = bool(event.get("mentioned_bot") or payload.get("mentioned_bot"))
    slash = bool(event.get("slash_command") or text.strip().startswith("/vango"))
    if bool(gating.get("require_mention_in_group", True)) and not (mentioned or slash):
        return GatingDecision(False, "group_mention_required")

    if not bool(gating.get("data_profiles_allowed_in_group", False)):
        return GatingDecision(False, "group_data_profile_dm_only")

    stateless = str(gating.get("group_history_mode") or "stateless") != "stateful"
    return GatingDecision(True, "group_allowed", stateless=stateless)


def _is_dm(chat_type: str) -> bool:
    return chat_type in {"p2p", "dm", "private", "single"}
