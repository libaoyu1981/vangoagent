"""Governed enterprise IM ingress.

The package intentionally keeps platform adapters behind a narrow contract.
Inbound events are authenticated, deduplicated, stored and acknowledged before
any governed dispatch work starts.
"""

from app.im.models import (
    DEFAULT_IM_MAX_ATTEMPTS,
    DEFAULT_IM_REPLAY_WINDOW_SECONDS,
    validate_channel_enable,
    validate_channel_spec,
)
from app.im.store import ImStore

__all__ = [
    "DEFAULT_IM_MAX_ATTEMPTS",
    "DEFAULT_IM_REPLAY_WINDOW_SECONDS",
    "ImStore",
    "validate_channel_enable",
    "validate_channel_spec",
]
