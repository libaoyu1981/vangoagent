from __future__ import annotations

import re
import secrets
import uuid
from dataclasses import dataclass

TRACEPARENT_VERSION = "00"
_TRACEPARENT_RE = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")


@dataclass(frozen=True)
class TraceContext:
    trace_id: str
    span_id: str
    trace_flags: str = "01"

    @property
    def traceparent(self) -> str:
        return f"{TRACEPARENT_VERSION}-{self.trace_id}-{self.span_id}-{self.trace_flags}"


def new_trace_context() -> TraceContext:
    return TraceContext(trace_id=uuid.uuid4().hex, span_id=_new_span_id())


def parse_traceparent(value: str | None) -> TraceContext | None:
    raw = (value or "").strip().lower()
    if not raw:
        return None
    match = _TRACEPARENT_RE.match(raw)
    if not match:
        return None
    trace_id, span_id, flags = match.groups()
    if trace_id == "0" * 32 or span_id == "0" * 16:
        return None
    return TraceContext(trace_id=trace_id, span_id=span_id, trace_flags=flags)


def context_from_headers(traceparent: str | None, legacy_trace_id: str | None = None) -> TraceContext:
    parsed = parse_traceparent(traceparent)
    if parsed is not None:
        return parsed
    legacy = (legacy_trace_id or "").strip().lower().replace("-", "")
    if re.fullmatch(r"[0-9a-f]{32}", legacy) and legacy != "0" * 32:
        return TraceContext(trace_id=legacy, span_id=_new_span_id())
    return new_trace_context()


def _new_span_id() -> str:
    while True:
        value = secrets.token_hex(8)
        if value != "0" * 16:
            return value
