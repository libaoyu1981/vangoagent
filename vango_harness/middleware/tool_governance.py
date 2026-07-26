from __future__ import annotations

import asyncio
import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from vango_harness.messages import ToolCall, ToolResult
from vango_harness.run_events import record_run_event
from vango_harness.tools.base import get_tool_metadata

from .base import Middleware

DEFAULT_TOOL_TIMEOUT_MS = 60_000


@dataclass
class FixedWindowRateLimiter:
    limit_per_minute: int
    calls: deque[float] = field(default_factory=deque)

    def allow(self, now: float | None = None) -> bool:
        if self.limit_per_minute <= 0:
            return False
        ts = time.monotonic() if now is None else now
        window_start = ts - 60
        while self.calls and self.calls[0] < window_start:
            self.calls.popleft()
        if len(self.calls) >= self.limit_per_minute:
            return False
        self.calls.append(ts)
        return True


class ToolGovernanceMiddleware(Middleware):
    """Runtime enforcement for ToolMetadata timeout and rate_limit declarations."""

    def __init__(self, registry, *, default_timeout_ms: int = DEFAULT_TOOL_TIMEOUT_MS):
        self.registry = registry
        self.default_timeout_ms = max(int(default_timeout_ms or DEFAULT_TOOL_TIMEOUT_MS), 1)
        self._limiters: dict[tuple[str, str, str], FixedWindowRateLimiter] = {}

    async def wrap_tool_call(self, ctx, call: ToolCall, call_next):
        tool = self.registry.get(call.name)
        meta = get_tool_metadata(tool)

        blocked = await self._rate_limit_block(ctx, call, meta.rate_limit)
        if blocked is not None:
            return blocked

        timeout_ms = _normalize_timeout_ms(meta.timeout_ms, self.default_timeout_ms)
        try:
            return await asyncio.wait_for(call_next(), timeout=timeout_ms / 1000)
        except asyncio.TimeoutError:
            payload = {
                "tool_name": call.name,
                "timeout_ms": timeout_ms,
                "risk_level": meta.risk_level,
                "side_effect": meta.side_effect,
            }
            await record_run_event(ctx, "tool_timeout", payload)
            return ToolResult(
                tool_call_id=call.id,
                is_error=True,
                content=f"Tool {call.name} timed out after {timeout_ms}ms.",
                meta={"tool_timeout": True, **payload},
            )

    async def _rate_limit_block(self, ctx, call: ToolCall, raw_limit: str | None) -> ToolResult | None:
        if raw_limit in (None, ""):
            return None
        limit = parse_rate_limit_per_minute(raw_limit)
        if limit is None:
            payload = {"tool_name": call.name, "rate_limit": str(raw_limit), "reason": "invalid_rate_limit"}
            await record_run_event(ctx, "tool_rate_limit_blocked", payload)
            return ToolResult(
                tool_call_id=call.id,
                is_error=True,
                content=f"Tool {call.name} blocked: invalid rate_limit metadata.",
                meta={"rate_limited": True, **payload},
            )

        key = (call.name, ctx.tenant_id or "default", ctx.identity.user_id or "anonymous")
        limiter = self._limiters.get(key)
        if limiter is None or limiter.limit_per_minute != limit:
            limiter = FixedWindowRateLimiter(limit)
            self._limiters[key] = limiter
        if limiter.allow():
            return None

        payload = {
            "tool_name": call.name,
            "limit_per_minute": limit,
            "tenant_id": key[1],
            "user_id": key[2],
            "reason": "rate_limited",
        }
        await record_run_event(ctx, "tool_rate_limit_blocked", payload)
        return ToolResult(
            tool_call_id=call.id,
            is_error=True,
            content=f"Tool {call.name} blocked by rate limit: {limit}/min.",
            meta={"rate_limited": True, **payload},
        )


def _normalize_timeout_ms(raw: Any, default_timeout_ms: int) -> int:
    if raw in (None, ""):
        return max(int(default_timeout_ms), 1)
    try:
        return max(int(raw), 1)
    except (TypeError, ValueError):
        return max(int(default_timeout_ms), 1)


def parse_rate_limit_per_minute(value: Any) -> int | None:
    if isinstance(value, int):
        return value if value >= 0 else None
    text = str(value or "").strip().lower()
    if not text:
        return None
    match = re.fullmatch(r"(\d+)\s*(?:/|per\s*)?\s*(m|min|minute|minutes|rpm)?", text)
    if match:
        return int(match.group(1))
    match = re.fullmatch(r"(\d+)\s*(?:calls?|requests?)\s*(?:/|per)\s*(m|min|minute|minutes)", text)
    if match:
        return int(match.group(1))
    return None
