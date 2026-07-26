"""LLM 调用重试：指数退避 + 抖动 + 尊重 Retry-After + 按状态码分类。stream/complete 共用。

对标 Claude Code withRetry：只重试可恢复错误（限流/过载/网关/连接），4xx 语义错误（400/401/403）
立即抛出不空转；退避封顶；尊重服务端 Retry-After。
"""
from __future__ import annotations

import asyncio
import random
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

# 可重试状态：超时/冲突/过早/限流/网关/过载（含智谱、Anthropic 的 529 过载）
RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}


def is_retryable(e: BaseException) -> bool:
    if isinstance(e, httpx.TransportError):  # 连接/读取/写入/超时
        return True
    if isinstance(e, httpx.HTTPStatusError):
        return e.response.status_code in RETRYABLE_STATUS
    return False


def _retry_after_seconds(e: BaseException) -> float | None:
    """解析 Retry-After：RFC 7231 允许 delta-seconds 数值，也允许 HTTP-date 形式。"""
    if not isinstance(e, httpx.HTTPStatusError):
        return None
    ra = e.response.headers.get("retry-after")
    if not ra:
        return None
    try:
        return max(0.0, float(ra))          # delta-seconds
    except ValueError:
        pass
    try:                                     # HTTP-date（如 'Wed, 21 Oct 2026 07:28:00 GMT'）
        dt = parsedate_to_datetime(ra)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (dt - datetime.now(timezone.utc)).total_seconds())
    except Exception:
        return None


async def backoff_sleep(attempt: int, e: BaseException, *, base: float = 0.5, cap: float = 32.0) -> None:
    """第 attempt 次失败后等待：优先 Retry-After，否则 base*2^attempt + ±25% 抖动；任何路径均封顶 cap 秒。"""
    ra = _retry_after_seconds(e)
    if ra is not None:
        delay = min(ra, cap)
    else:
        raw = base * (2 ** attempt)
        delay = min(cap, raw * (0.75 + random.random() * 0.5))  # 抖动后再封顶，保证 ≤ cap
    await asyncio.sleep(delay)
