"""RunTrace helper functions.

The harness only knows about a sink object attached to RunContext.state. Concrete
storage stays in app.persistence so vango_harness remains framework-neutral.
"""
from __future__ import annotations

import asyncio
import inspect
from typing import Any

from .context import RunContext

SINK_STATE_KEY = "run_event_sink"
USAGE_LEDGER_STATE_KEY = "usage_ledger"


async def record_run_event(ctx: RunContext, event_type: str, payload: dict[str, Any] | None = None) -> dict | None:
    """Append a run event through the optional context sink.

    Missing sink is a no-op so tests and non-gateway callers keep the old loop
    behavior. Storage failures are recorded on ctx.state and do not break chat.
    """
    sink = ctx.state.get(SINK_STATE_KEY)
    if sink is None:
        return None
    try:
        append = getattr(sink, "append")
        if inspect.iscoroutinefunction(append):
            row = await append(ctx, event_type, payload or {})
        else:
            row = await asyncio.to_thread(append, ctx, event_type, payload or {})
        await _record_usage_ledger(ctx, row)
        return row
    except Exception as e:  # tracing must not take down the user-visible run
        ctx.state.setdefault("run_event_errors", []).append(f"{type(e).__name__}: {e}")
        return None


def with_event_meta(
    ctx: RunContext,
    event_type: str,
    data: dict[str, Any] | None = None,
    row: dict | None = None,
) -> dict[str, Any]:
    """Return SSE data enriched with RunTrace correlation fields."""
    out = dict(data or {})
    out.setdefault("run_id", ctx.run_id)
    out.setdefault("event_type", event_type)
    if ctx.request_id:
        out.setdefault("request_id", ctx.request_id)
    if ctx.trace_id:
        out.setdefault("trace_id", ctx.trace_id)
    if row and row.get("seq") is not None:
        out.setdefault("seq", row["seq"])
    return out


async def _record_usage_ledger(ctx: RunContext, row: dict | None) -> None:
    ledger = ctx.state.get(USAGE_LEDGER_STATE_KEY)
    if ledger is None or not row:
        return
    try:
        record = getattr(ledger, "record_event")
        if inspect.iscoroutinefunction(record):
            await record(row)
        else:
            await asyncio.to_thread(record, row)
    except Exception as e:
        ctx.state.setdefault("usage_ledger_errors", []).append(f"{type(e).__name__}: {e}")
