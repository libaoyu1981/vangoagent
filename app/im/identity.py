from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from vango_harness.context import Identity

IdentityProvider = Callable[[str, dict[str, Any], dict[str, Any]], Awaitable[Identity | None]]


class ImIdentityError(ValueError):
    pass


class ImIdentityResolver:
    def __init__(self, store, identity_provider: IdentityProvider):
        self.store = store
        self.identity_provider = identity_provider

    async def resolve(self, channel: dict[str, Any], event: dict[str, Any]) -> Identity:
        binding = self.store.approved_binding(channel["channel_id"], str(event.get("platform_user_id_hash") or ""))
        if not binding:
            raise ImIdentityError("im_binding_not_approved")
        identity = await self.identity_provider(binding["yudao_user_id"], channel, binding)
        if identity is None:
            raise ImIdentityError("yudao_permission_snapshot_failed")
        attrs = dict(identity.attrs or {})
        attrs.setdefault("tenant_id", channel["tenant_id"])
        attrs.setdefault("tenant_source", "im")
        return Identity(
            user_id=identity.user_id,
            channel_user_id=f"im:{channel.get('platform')}:{str(event.get('platform_user_id_hash') or '')[:16]}",
            roles=list(identity.roles or []),
            permissions=list(identity.permissions or []),
            attrs=attrs,
        )
