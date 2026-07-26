from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from app.im.platforms.base import BaseImAdapter


@dataclass(frozen=True)
class ImPlatformEntry:
    name: str
    label: str
    adapter_factory: Callable[[dict], BaseImAdapter]
    required_secret_refs: tuple[str, ...]
    supports_webhook: bool
    supports_websocket: bool
    supports_interactive_card: bool
    supports_delivery_receipt: bool
    supports_proactive_send: bool
    max_body_bytes: int
    max_message_length: int
    ack_strategy: str = "immediate_then_async"


class ImPlatformRegistry:
    def __init__(self):
        self._entries: dict[str, ImPlatformEntry] = {}

    def register(self, entry: ImPlatformEntry) -> None:
        self._entries[entry.name] = entry

    def get(self, name: str) -> ImPlatformEntry:
        try:
            return self._entries[name]
        except KeyError as exc:
            raise KeyError(f"unknown_im_platform:{name}") from exc

    def all(self) -> list[ImPlatformEntry]:
        return list(self._entries.values())


def build_default_registry() -> ImPlatformRegistry:
    from app.im.platforms.feishu import FeishuImAdapter, FEISHU_ENTRY
    from app.im.platforms.wecom import WECOM_ENTRY, WeComImAdapter

    registry = ImPlatformRegistry()
    registry.register(FEISHU_ENTRY.with_factory(lambda config: FeishuImAdapter(config)))
    registry.register(WECOM_ENTRY.with_factory(lambda config: WeComImAdapter(config)))
    return registry


def _entry_with_factory(self: ImPlatformEntry, factory: Callable[[dict], BaseImAdapter]) -> ImPlatformEntry:
    return ImPlatformEntry(
        name=self.name,
        label=self.label,
        adapter_factory=factory,
        required_secret_refs=self.required_secret_refs,
        supports_webhook=self.supports_webhook,
        supports_websocket=self.supports_websocket,
        supports_interactive_card=self.supports_interactive_card,
        supports_delivery_receipt=self.supports_delivery_receipt,
        supports_proactive_send=self.supports_proactive_send,
        max_body_bytes=self.max_body_bytes,
        max_message_length=self.max_message_length,
        ack_strategy=self.ack_strategy,
    )


setattr(ImPlatformEntry, "with_factory", _entry_with_factory)
