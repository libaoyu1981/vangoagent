from __future__ import annotations

from typing import Any, Protocol

from app.im.models import ImDeliveryResult


class BaseImAdapter(Protocol):
    config: dict[str, Any]

    async def connect(self) -> None:
        ...

    async def disconnect(self, reason: str = "") -> None:
        ...

    async def send(self, *, channel: dict[str, Any], chat_id_hash: str, text: str) -> ImDeliveryResult:
        ...

    async def send_approval_card(self, *, channel: dict[str, Any], approval: dict[str, Any], token: str) -> ImDeliveryResult:
        ...

    async def send_proactive(self, *, channel: dict[str, Any], target: dict[str, Any], text: str) -> ImDeliveryResult:
        ...
