from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass, field
from typing import Any, Literal

from app.automation.policy import FORBIDDEN_EXEC_KEYS, validate_allowlist
from vango_harness.secrets.ref import parse_secret_ref

DEFAULT_IM_REPLAY_WINDOW_SECONDS = 300
DEFAULT_IM_MAX_ATTEMPTS = 3
DEFAULT_IM_MAX_BODY_BYTES = 256 * 1024

CHANNEL_STATUSES = {"proposed", "approved", "enabled", "disabled", "rolled_back"}
CONNECTION_STATES = {"disabled", "connecting", "connected", "degraded", "disconnected"}
INGRESS_STATUSES = {"accepted", "rejected", "duplicate", "failed"}
DISPATCH_STATUSES = {"not_queued", "queued", "running", "succeeded", "skipped", "failed", "dead_letter"}
QUEUE_STATUSES = {"queued", "running", "succeeded", "failed", "dead_letter", "skipped"}
BINDING_STATUSES = {"proposed", "approved", "disabled"}


@dataclass(frozen=True)
class ImInboundEvent:
    channel_id: str
    tenant_id: str
    platform: str
    platform_event_id: str
    platform_user_id_hash: str
    chat_id_hash: str
    chat_type: str
    message_type: str
    replay_key: str
    content_sha256: str = ""
    text_preview: str = ""
    message_text: str = ""
    mentioned_bot: bool = False
    slash_command: bool = False
    action: dict[str, Any] = field(default_factory=dict)
    _raw_chat_id: str = ""  # 内存态透传，不持久化——仅用于 outbound 回复


@dataclass(frozen=True)
class ImDeliveryResult:
    ok: bool
    platform: str
    platform_message_id: str = ""
    platform_thread_id: str = ""
    chat_id_hash: str = ""
    status: str = "sent"
    error: str = ""
    raw_sha256: str = ""
    content_included: bool = False


def stable_hash(value: str, *, secret: str = "") -> str:
    raw = str(value or "").encode("utf-8")
    if secret:
        return hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return hashlib.sha256(raw).hexdigest()


def redact_display(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if len(raw) <= 2:
        return f"{raw[0]}***"
    return f"{raw[:1]}***{raw[-1:]}"


def _json_clone(value: Any) -> Any:
    return json.loads(json.dumps(value or {}, ensure_ascii=False, default=str))


def _int_between(value: Any, default: int, low: int, high: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return min(max(parsed, low), high)


def _secret_ref_required(value: str, key: str) -> None:
    if parse_secret_ref(str(value or "").strip()) is None:
        raise ValueError(f"{key}_must_be_secretref")


def _validate_secret_refs(spec: dict[str, Any]) -> None:
    refs = spec.get("credential_refs")
    if refs is None:
        spec["credential_refs"] = {}
        return
    if not isinstance(refs, dict):
        raise ValueError("credential_refs_must_be_object")
    for key, value in refs.items():
        if value in (None, ""):
            continue
        if key.endswith("_ref") or key in {
            "app_id",
            "app_secret",
            "verification_token",
            "encrypt_key",
            "signing_secret",
            "yudao_permission_service_token",
        }:
            _secret_ref_required(str(value), f"credential_refs.{key}")
        else:
            raise ValueError(f"unsupported_credential_ref:{key}")


def validate_channel_spec(
    spec: dict[str, Any],
    *,
    tenant_id: str,
    project: str,
    profile_key: str | None,
) -> dict[str, Any]:
    if not isinstance(spec, dict):
        raise ValueError("spec_must_be_object")
    out = _json_clone(spec)
    forbidden = sorted(FORBIDDEN_EXEC_KEYS & set(out))
    if forbidden:
        raise ValueError(f"forbidden_execution_keys:{','.join(forbidden)}")
    platform = str(out.get("platform") or "feishu").strip().lower()
    if platform not in {"feishu", "wecom"}:
        raise ValueError("unsupported_im_platform")
    mode = str(out.get("connection_mode") or "websocket").strip().lower()
    if mode not in {"websocket", "webhook"}:
        raise ValueError("unsupported_im_connection_mode")
    target = str(out.get("target") or "agent_turn").strip()
    if target != "agent_turn":
        raise ValueError("only_agent_turn_target_supported")

    out["platform"] = platform
    out["connection_mode"] = mode
    out["target"] = "agent_turn"
    out.setdefault("prompt_template", "${message}")
    out["allowlist"] = out.get("allowlist") or {
        "tenant_ids": [tenant_id or "default"],
        "projects": [project],
        "profile_keys": [profile_key or "*"],
    }
    validate_allowlist(out, tenant_id=tenant_id or "default", project=project, profile_key=profile_key)

    _validate_secret_refs(out)
    limits = dict(out.get("limits") or {})
    limits["timeout_seconds"] = _int_between(
        limits.get("timeout_seconds", out.get("timeout_seconds")),
        60,
        1,
        300,
    )
    limits["concurrency"] = 1
    limits["max_body_bytes"] = _int_between(limits.get("max_body_bytes"), DEFAULT_IM_MAX_BODY_BYTES, 1024, 1024 * 1024)
    limits["replay_window_seconds"] = _int_between(
        limits.get("replay_window_seconds"),
        DEFAULT_IM_REPLAY_WINDOW_SECONDS,
        30,
        3600,
    )
    limits["max_events_per_minute_per_channel"] = _int_between(
        limits.get("max_events_per_minute_per_channel"),
        60,
        1,
        600,
    )
    limits["max_events_per_minute_per_user"] = _int_between(limits.get("max_events_per_minute_per_user"), 20, 1, 300)
    limits["dispatch_queue_max_depth"] = _int_between(limits.get("dispatch_queue_max_depth"), 100, 1, 1000)
    limits["busy_policy"] = str(limits.get("busy_policy") or "ack_and_enqueue")
    out["limits"] = limits

    gating = dict(out.get("gating") or {})
    gating.setdefault("identity_binding_required", True)
    gating.setdefault("require_mention_in_group", True)
    gating.setdefault("group_history_mode", "stateless")
    gating.setdefault("data_profiles_allowed_in_group", False)
    gating.setdefault("allowed_chat_hashes", [])
    out["gating"] = gating

    approval = dict(out.get("approval") or {})
    approval.setdefault("allow_requester_approval", False)
    approval.setdefault("route", "approver_bindings")
    approval.setdefault("approval_chat_operator_policy", "validate_operator_on_click")
    out["approval"] = approval

    out.setdefault("transport", {})
    out.setdefault("budget", {})
    out["timeout_seconds"] = limits["timeout_seconds"]
    out["concurrency"] = 1
    out["payload_untrusted"] = True
    out["content_included"] = False
    out["command_allowed"] = False
    out["schema_version"] = "p1h-7.im-channel-spec.v1"
    return out


def validate_channel_enable(channel: dict[str, Any]) -> None:
    spec = dict(channel.get("spec") or {})
    refs = dict(spec.get("credential_refs") or {})
    platform = str(spec.get("platform") or channel.get("platform") or "").lower()
    mode = str(spec.get("connection_mode") or channel.get("connection_mode") or "").lower()
    if platform == "feishu" and mode == "websocket":
        for key in ("app_id_ref", "app_secret_ref"):
            _secret_ref_required(str(refs.get(key) or refs.get(key.removesuffix("_ref")) or ""), f"credential_refs.{key}")
    if platform == "feishu" and mode == "webhook":
        webhook = dict((spec.get("transport") or {}).get("webhook") or {})
        if not bool(webhook.get("public_ingress_approved")):
            raise ValueError("webhook_public_ingress_not_approved")
        for key in ("verification_token_ref", "encrypt_key_ref"):
            _secret_ref_required(str(refs.get(key) or refs.get(key.removesuffix("_ref")) or ""), f"credential_refs.{key}")
    if bool(spec.get("encrypted_webhook")) and not (refs.get("encrypt_key_ref") or refs.get("encrypt_key")):
        raise ValueError("encrypt_key_ref_required")


def state_pair_allowed(ingress_status: str, dispatch_status: str) -> bool:
    if ingress_status not in INGRESS_STATUSES or dispatch_status not in DISPATCH_STATUSES:
        return False
    if ingress_status == "accepted":
        return dispatch_status in {"queued", "running", "succeeded", "skipped", "failed", "dead_letter"}
    if ingress_status in {"rejected", "failed"}:
        return dispatch_status == "not_queued"
    if ingress_status == "duplicate":
        return dispatch_status == "not_queued"
    return False


def action_token_hash(token: str) -> str:
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()
