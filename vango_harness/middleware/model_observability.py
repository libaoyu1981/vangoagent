"""Model-call observability for streaming and non-streaming paths."""
from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from vango_harness.context import RunContext
from vango_harness.models.base import ChatChunk, ChatResponse, ModelRequest
from vango_harness.observability.logging import log_extra
from vango_harness.run_events import record_run_event

from .base import Middleware

logger = logging.getLogger(__name__)


def _duration_ms(start: float) -> int:
    return int((time.perf_counter() - start) * 1000)


def _request_payload(req: ModelRequest) -> dict[str, Any]:
    return {
        "model": req.model,
        "step": req.meta.get("step"),
        "message_count": len(req.messages),
        "tools_count": len(req.tools or []),
    }


class ModelObservabilityMiddleware(Middleware):
    async def wrap_model_call(
        self,
        ctx: RunContext,
        req: ModelRequest,
        call_next: Callable[[], Awaitable[ChatResponse]],
    ) -> ChatResponse:
        payload = _request_payload(req)
        await record_run_event(ctx, "model_call_started", payload)
        logger.info("model_call_started", extra=log_extra(ctx, event_type="model_call_started", **payload))
        start = time.perf_counter()
        try:
            resp = await call_next()
        except Exception as e:
            error_payload = {
                **payload,
                "duration_ms": _duration_ms(start),
                "error_type": type(e).__name__,
                "message": str(e),
            }
            await record_run_event(ctx, "model_call_error", error_payload)
            logger.exception("model_call_error", extra=log_extra(ctx, event_type="model_call_error", **error_payload))
            raise

        done_payload = {
            **payload,
            "duration_ms": _duration_ms(start),
            "finish_reason": resp.finish_reason,
            "usage": resp.usage or {},
            "content_chars": len(resp.message.content or ""),
            "tool_call_count": len(resp.message.tool_calls or []),
        }
        await record_run_event(ctx, "model_call_finished", done_payload)
        logger.info("model_call_finished", extra=log_extra(ctx, event_type="model_call_finished", **done_payload))
        return resp

    async def wrap_model_stream(
        self,
        ctx: RunContext,
        req: ModelRequest,
        call_next: Callable[[], AsyncIterator[ChatChunk]],
    ) -> AsyncIterator[ChatChunk]:
        payload = _request_payload(req)
        await record_run_event(ctx, "model_call_started", payload)
        logger.info("model_call_started", extra=log_extra(ctx, event_type="model_call_started", **payload))
        start = time.perf_counter()
        chunk_count = 0
        content_chars = 0
        reasoning_chars = 0
        tool_call_delta_count = 0
        finish_reason: str | None = None
        usage: dict[str, Any] = {}
        try:
            async for chunk in call_next():
                chunk_count += 1
                if chunk.delta_content:
                    content_chars += len(chunk.delta_content)
                if chunk.delta_reasoning:
                    reasoning_chars += len(chunk.delta_reasoning)
                if chunk.tool_call_deltas:
                    tool_call_delta_count += len(chunk.tool_call_deltas)
                if chunk.finish_reason:
                    finish_reason = chunk.finish_reason
                if chunk.usage:
                    usage = dict(chunk.usage)
                yield chunk
        except Exception as e:
            error_payload = {
                **payload,
                "duration_ms": _duration_ms(start),
                "error_type": type(e).__name__,
                "message": str(e),
                "chunk_count": chunk_count,
            }
            await record_run_event(ctx, "model_call_error", error_payload)
            logger.exception("model_call_error", extra=log_extra(ctx, event_type="model_call_error", **error_payload))
            raise

        done_payload = {
            **payload,
            "duration_ms": _duration_ms(start),
            "finish_reason": finish_reason,
            "usage": usage,
            "chunk_count": chunk_count,
            "content_chars": content_chars,
            "reasoning_chars": reasoning_chars,
            "tool_call_delta_count": tool_call_delta_count,
        }
        await record_run_event(ctx, "model_call_finished", done_payload)
        logger.info("model_call_finished", extra=log_extra(ctx, event_type="model_call_finished", **done_payload))
