from __future__ import annotations

import json
import logging
import secrets
import time
from dataclasses import dataclass
from typing import Any

import httpx
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from app.im.models import DEFAULT_IM_MAX_BODY_BYTES, ImDeliveryResult, ImInboundEvent, stable_hash
from app.im.registry import ImPlatformEntry
from app.im.security import (
    ImSecurityError,
    header,
    parse_json_body,
    resolve_secret,
    sha256_hex,
    timing_safe_equal,
    verify_timestamp,
)
from vango_harness.secrets.resolver import SecretResolver

logger = logging.getLogger(__name__)

FEISHU_API_BASE = "https://open.feishu.cn/open-apis"
TOKEN_REFRESH_BUFFER_SECONDS = 120


@dataclass(frozen=True)
class FeishuVerification:
    kind: str
    event: ImInboundEvent | None = None
    challenge: str = ""
    duplicate: bool = False
    duplicate_of_event_id: str = ""


class FeishuWebhookVerifier:
    def __init__(self, store, resolver: SecretResolver | None = None):
        self.store = store
        self.resolver = resolver or SecretResolver()

    def verify(self, channel: dict[str, Any], *, headers: dict[str, str], body: bytes, event_id: str | None = None) -> FeishuVerification:
        spec = dict(channel.get("spec") or {})
        limits = dict(spec.get("limits") or {})
        max_body = int(limits.get("max_body_bytes") or DEFAULT_IM_MAX_BODY_BYTES)
        if len(body or b"") > max_body:
            raise ImSecurityError("body_too_large")
        content_type = header(headers, "content-type").lower()
        if content_type and "application/json" not in content_type:
            raise ImSecurityError("content_type_invalid")

        refs = dict(spec.get("credential_refs") or {})
        token_ref = str(refs.get("verification_token_ref") or refs.get("verification_token") or "")
        encrypt_key_ref = str(refs.get("encrypt_key_ref") or refs.get("encrypt_key") or "")
        token = resolve_secret(token_ref, resolver=self.resolver, name="verification_token")
        encrypt_key = resolve_secret(encrypt_key_ref, resolver=self.resolver, name="encrypt_key")
        self._verify_signature(headers, body, encrypt_key, int(limits.get("replay_window_seconds") or 300))

        payload = parse_json_body(body)
        if "encrypt" in payload:
            payload = parse_json_body(_decrypt_feishu_payload(str(payload.get("encrypt") or ""), encrypt_key))
        payload_token = _payload_token(payload)
        if not payload_token or not timing_safe_equal(payload_token, token):
            raise ImSecurityError("verification_token_invalid")

        if payload.get("type") == "url_verification":
            challenge = str(payload.get("challenge") or "")
            if not challenge:
                raise ImSecurityError("challenge_missing")
            return FeishuVerification(kind="challenge", challenge=challenge)

        normalized = _normalize_event(channel, payload)
        replay_key = normalized.replay_key
        queue_event_id = event_id or f"imev_{secrets.token_hex(9)}"
        ok, duplicate_of = self.store.remember_replay(
            channel["channel_id"],
            replay_key,
            event_id=queue_event_id,
            ttl_seconds=int(limits.get("replay_window_seconds") or 300),
        )
        if not ok:
            return FeishuVerification(kind="event", event=normalized, duplicate=True, duplicate_of_event_id=duplicate_of or "")
        return FeishuVerification(kind="event", event=normalized)

    def _verify_signature(self, headers: dict[str, str], body: bytes, encrypt_key: str, window_seconds: int) -> None:
        ts = header(headers, "x-lark-request-timestamp") or header(headers, "x-feishu-request-timestamp")
        nonce = header(headers, "x-lark-request-nonce") or header(headers, "x-feishu-request-nonce")
        supplied = header(headers, "x-lark-signature") or header(headers, "x-feishu-signature")
        verify_timestamp(ts, window_seconds=window_seconds)
        if not nonce:
            raise ImSecurityError("nonce_required")
        if not supplied:
            raise ImSecurityError("signature_required")
        expected = sha256_hex(f"{ts}{nonce}{encrypt_key}".encode("utf-8") + body)
        if not timing_safe_equal(supplied.strip(), expected):
            raise ImSecurityError("signature_invalid")


class _TokenCache:
    """飞书 tenant_access_token 缓存，避免每次发消息都请求新 token。"""

    def __init__(self):
        self._token: str = ""
        self._expires_at: float = 0.0

    def get(self) -> str | None:
        if self._token and time.time() < self._expires_at:
            return self._token
        return None

    def set(self, token: str, expires_in: int) -> None:
        self._token = token
        self._expires_at = time.time() + max(expires_in - TOKEN_REFRESH_BUFFER_SECONDS, 60)


class FeishuImAdapter:
    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.connected = False
        self._token_cache = _TokenCache()
        self._resolver = SecretResolver()

    def _credential_refs(self, channel: dict[str, Any]) -> dict[str, str]:
        spec = dict((channel or self.config).get("spec") or {})
        return dict(spec.get("credential_refs") or {})

    def _resolve_credential(self, channel: dict[str, Any], key: str) -> str:
        refs = self._credential_refs(channel)
        ref_value = str(refs.get(f"{key}_ref") or refs.get(key) or "")
        return resolve_secret(ref_value, resolver=self._resolver, name=key)

    async def _get_tenant_access_token(self, channel: dict[str, Any]) -> str:
        cached = self._token_cache.get()
        if cached:
            return cached
        app_id = self._resolve_credential(channel, "app_id")
        app_secret = self._resolve_credential(channel, "app_secret")
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(
                f"{FEISHU_API_BASE}/auth/v3/tenant_access_token/internal",
                json={"app_id": app_id, "app_secret": app_secret},
            )
            resp.raise_for_status()
            data = resp.json()
        if data.get("code") != 0:
            raise RuntimeError(f"feishu_token_error: {data.get('msg')}")
        token = str(data.get("tenant_access_token") or "")
        expires_in = int(data.get("expire") or 7200)
        self._token_cache.set(token, expires_in)
        logger.info("feishu tenant_access_token refreshed, expires_in=%d", expires_in)
        return token

    def _build_content(self, text: str) -> tuple[str, str]:
        """将 agent 输出转为飞书消息格式。优先 interactive card（支持 markdown）。"""
        if len(text) <= 4096:
            card = {
                "config": {"wide_screen_mode": True},
                "elements": [{"tag": "markdown", "content": text}],
            }
            return "interactive", json.dumps(card, ensure_ascii=False)
        chunks = [text[i:i + 4000] for i in range(0, len(text), 4000)]
        elements = [{"tag": "markdown", "content": chunk} for chunk in chunks]
        card = {"config": {"wide_screen_mode": True}, "elements": elements}
        return "interactive", json.dumps(card, ensure_ascii=False)

    async def connect(self) -> None:
        self.connected = True

    async def disconnect(self, reason: str = "") -> None:
        self.connected = False

    async def send(self, *, channel: dict[str, Any], chat_id_hash: str, text: str) -> ImDeliveryResult:
        digest = sha256_hex(text)
        if not text.strip():
            return ImDeliveryResult(ok=False, platform="feishu", status="failed", error="empty_text")

        event = (channel or {}).get("_event") or {}
        chat_id = str(event.get("_chat_id") or "")
        if not chat_id:
            spec = dict((channel or {}).get("spec") or {})
            chat_id = str(spec.get("default_chat_id") or "")
        if not chat_id:
            return ImDeliveryResult(ok=False, platform="feishu", status="failed", error="chat_id_missing")

        try:
            token = await self._get_tenant_access_token(channel)
            msg_type, content = self._build_content(text)
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(
                    f"{FEISHU_API_BASE}/im/v1/messages",
                    params={"receive_id_type": "chat_id"},
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "receive_id": chat_id,
                        "msg_type": msg_type,
                        "content": content,
                    },
                )
                resp.raise_for_status()
                data = resp.json()
            if data.get("code") != 0:
                error_msg = str(data.get("msg") or "unknown_feishu_error")
                logger.warning("feishu send failed: code=%s msg=%s", data.get("code"), error_msg)
                return ImDeliveryResult(ok=False, platform="feishu", status="failed", error=error_msg)
            msg_data = data.get("data") or {}
            platform_msg_id = str(msg_data.get("message_id") or "")
            logger.info("feishu message sent: message_id=%s chat_id=%s", platform_msg_id, chat_id[:8])
            return ImDeliveryResult(
                ok=True,
                platform="feishu",
                platform_message_id=platform_msg_id,
                platform_thread_id=chat_id_hash,
                chat_id_hash=chat_id_hash,
                raw_sha256=digest,
                content_included=True,
            )
        except Exception as exc:
            logger.exception("feishu send error")
            return ImDeliveryResult(ok=False, platform="feishu", status="failed", error=f"{type(exc).__name__}: {exc}")

    async def send_approval_card(self, *, channel: dict[str, Any], approval: dict[str, Any], token: str) -> ImDeliveryResult:
        digest = sha256_hex(f"{approval.get('approval_id')}:{token}")
        event = (channel or {}).get("_event") or {}
        chat_id = str(event.get("_chat_id") or "")
        if not chat_id:
            spec = dict((channel or {}).get("spec") or {})
            chat_id = str(spec.get("default_chat_id") or "")
        if not chat_id:
            return ImDeliveryResult(ok=False, platform="feishu", status="failed", error="chat_id_missing")

        try:
            access_token = await self._get_tenant_access_token(channel)
            approval_id = str(approval.get("approval_id") or "")
            title = str(approval.get("title") or "审批请求")
            description = str(approval.get("description") or "")
            callback_url = str(approval.get("callback_url") or "")
            card = {
                "config": {"wide_screen_mode": True},
                "header": {"title": {"tag": "plain_text", "content": f"🔔 {title}"}},
                "elements": [
                    {"tag": "markdown", "content": description or f"审批 ID: {approval_id}"},
                    {"tag": "action", "actions": [
                        {"tag": "button", "text": {"tag": "plain_text", "content": "✅ 批准"}, "type": "primary",
                         "value": json.dumps({"action": "approve", "token": token, "approval_id": approval_id})},
                        {"tag": "button", "text": {"tag": "plain_text", "content": "❌ 拒绝"}, "type": "danger",
                         "value": json.dumps({"action": "reject", "token": token, "approval_id": approval_id})},
                    ]},
                ],
            }
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(
                    f"{FEISHU_API_BASE}/im/v1/messages",
                    params={"receive_id_type": "chat_id"},
                    headers={"Authorization": f"Bearer {access_token}"},
                    json={
                        "receive_id": chat_id,
                        "msg_type": "interactive",
                        "content": json.dumps(card, ensure_ascii=False),
                    },
                )
                resp.raise_for_status()
                data = resp.json()
            if data.get("code") != 0:
                return ImDeliveryResult(ok=False, platform="feishu", status="failed", error=str(data.get("msg")))
            msg_data = data.get("data") or {}
            return ImDeliveryResult(
                ok=True,
                platform="feishu",
                platform_message_id=str(msg_data.get("message_id") or ""),
                status="sent",
                raw_sha256=digest,
                content_included=True,
            )
        except Exception as exc:
            logger.exception("feishu approval card send error")
            return ImDeliveryResult(ok=False, platform="feishu", status="failed", error=f"{type(exc).__name__}: {exc}")

    async def send_proactive(self, *, channel: dict[str, Any], target: dict[str, Any], text: str) -> ImDeliveryResult:
        if not target.get("approved"):
            return ImDeliveryResult(ok=False, platform="feishu", status="failed", error="proactive_target_not_approved")
        chat_id = str(target.get("chat_id") or "")
        if not chat_id:
            return ImDeliveryResult(ok=False, platform="feishu", status="failed", error="proactive_chat_id_missing")
        patched_channel = {**channel, "_event": {"_chat_id": chat_id}}
        return await self.send(channel=patched_channel, chat_id_hash=str(target.get("chat_id_hash") or stable_hash(chat_id)), text=text)


def _payload_token(payload: dict[str, Any]) -> str:
    header_payload = payload.get("header") if isinstance(payload.get("header"), dict) else {}
    return str(payload.get("token") or header_payload.get("token") or "")


def _normalize_event(channel: dict[str, Any], payload: dict[str, Any]) -> ImInboundEvent:
    header_payload = payload.get("header") if isinstance(payload.get("header"), dict) else {}
    event_payload = payload.get("event") if isinstance(payload.get("event"), dict) else payload
    message = event_payload.get("message") if isinstance(event_payload.get("message"), dict) else {}
    sender = event_payload.get("sender") if isinstance(event_payload.get("sender"), dict) else {}
    sender_id = sender.get("sender_id") if isinstance(sender.get("sender_id"), dict) else {}
    event_id = str(header_payload.get("event_id") or event_payload.get("event_id") or message.get("message_id") or "")
    user_id = str(sender_id.get("user_id") or sender_id.get("open_id") or sender_id.get("union_id") or event_payload.get("operator_id") or "")
    chat_id = str(message.get("chat_id") or event_payload.get("chat_id") or "")
    content = _message_text(message)
    text = content.strip()
    event_type = str(header_payload.get("event_type") or payload.get("type") or event_payload.get("type") or "message")
    replay_key = event_id or sha256_hex(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return ImInboundEvent(
        channel_id=channel["channel_id"],
        tenant_id=channel["tenant_id"],
        platform="feishu",
        platform_event_id=event_id,
        platform_user_id_hash=stable_hash(user_id),
        chat_id_hash=stable_hash(chat_id),
        chat_type=str(message.get("chat_type") or event_payload.get("chat_type") or "p2p"),
        message_type=str(message.get("message_type") or event_type),
        replay_key=replay_key,
        content_sha256=sha256_hex(text),
        text_preview=text[:80],
        message_text=text,
        mentioned_bot=bool(event_payload.get("mentioned_bot") or "@_user_" in text or "@bot" in text.lower()),
        slash_command=text.startswith("/vango"),
        action=_action_payload(event_payload),
        _raw_chat_id=chat_id,
    )


def _message_text(message: dict[str, Any]) -> str:
    raw = message.get("content")
    if isinstance(raw, dict):
        return str(raw.get("text") or "")
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return str(parsed.get("text") or "")
        except json.JSONDecodeError:
            return raw
    return ""


def _action_payload(event_payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(event_payload, dict):
        return {}
    action = event_payload.get("action")
    if isinstance(action, dict):
        return action
    return {}


def _decrypt_feishu_payload(encrypted_b64: str, encrypt_key: str) -> bytes:
    encrypted = __import__("base64").b64decode(encrypted_b64)
    key = __import__("hashlib").sha256(encrypt_key.encode("utf-8")).digest()
    iv = key[:16]
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    decryptor = cipher.decryptor()
    padded = decryptor.update(encrypted) + decryptor.finalize()
    if not padded:
        raise ImSecurityError("decrypt_empty")
    pad_len = padded[-1]
    if pad_len < 1 or pad_len > 16:
        raise ImSecurityError("decrypt_padding_invalid")
    return padded[:-pad_len]


FEISHU_ENTRY = ImPlatformEntry(
    name="feishu",
    label="Feishu/Lark",
    adapter_factory=lambda config: FeishuImAdapter(config),
    required_secret_refs=("app_id_ref", "app_secret_ref", "verification_token_ref", "encrypt_key_ref"),
    supports_webhook=True,
    supports_websocket=True,
    supports_interactive_card=True,
    supports_delivery_receipt=True,
    supports_proactive_send=True,
    max_body_bytes=DEFAULT_IM_MAX_BODY_BYTES,
    max_message_length=4096,
)
