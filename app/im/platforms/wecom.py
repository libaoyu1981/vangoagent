from __future__ import annotations

from typing import Any

from app.im.models import DEFAULT_IM_MAX_BODY_BYTES, ImDeliveryResult
from app.im.registry import ImPlatformEntry


class WeComImAdapter:
    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.connected = False

    async def connect(self) -> None:
        self.connected = False
        raise RuntimeError("wecom_adapter_skeleton_disabled")

    async def disconnect(self, reason: str = "") -> None:
        self.connected = False

    async def send(self, *, channel: dict[str, Any], chat_id_hash: str, text: str) -> ImDeliveryResult:
        return ImDeliveryResult(ok=False, platform="wecom", status="failed", error="wecom_adapter_skeleton_disabled")

    async def send_approval_card(self, *, channel: dict[str, Any], approval: dict[str, Any], token: str) -> ImDeliveryResult:
        return ImDeliveryResult(ok=False, platform="wecom", status="failed", error="wecom_adapter_skeleton_disabled")

    async def send_proactive(self, *, channel: dict[str, Any], target: dict[str, Any], text: str) -> ImDeliveryResult:
        return ImDeliveryResult(ok=False, platform="wecom", status="failed", error="wecom_adapter_skeleton_disabled")


WECOM_ENTRY = ImPlatformEntry(
    name="wecom",
    label="WeCom",
    adapter_factory=lambda config: WeComImAdapter(config),
    required_secret_refs=("corp_id_ref", "corp_secret_ref", "token_ref", "encoding_aes_key_ref"),
    supports_webhook=True,
    supports_websocket=True,
    supports_interactive_card=False,
    supports_delivery_receipt=True,
    supports_proactive_send=False,
    max_body_bytes=DEFAULT_IM_MAX_BODY_BYTES,
    max_message_length=4096,
)
