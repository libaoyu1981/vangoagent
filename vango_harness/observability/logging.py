"""Small structured logging helpers for request/run correlation."""
from __future__ import annotations

import logging
from typing import Any

from vango_harness.context import RunContext

_CORRELATION_KEYS = ("request_id", "trace_id", "run_id", "tenant_id", "project")
_RESERVED_LOG_ATTRS = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}


class CorrelationFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        for key in _CORRELATION_KEYS:
            if not hasattr(record, key):
                setattr(record, key, "-")
        return super().format(record)


def configure_logging(level: str | int = "INFO") -> None:
    """Configure a conservative default formatter if the app has not done so."""
    root = logging.getLogger()
    numeric_level = logging.getLevelName(str(level).upper()) if isinstance(level, str) else level
    if not isinstance(numeric_level, int):
        numeric_level = logging.INFO
    fmt = (
        "%(asctime)s %(levelname)s %(name)s "
        "request_id=%(request_id)s trace_id=%(trace_id)s run_id=%(run_id)s "
        "tenant_id=%(tenant_id)s project=%(project)s %(message)s"
    )
    formatter = CorrelationFormatter(fmt)
    if not root.handlers:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        root.addHandler(stream_handler)
    else:
        for existing_handler in root.handlers:
            if existing_handler.formatter is None:
                existing_handler.setFormatter(formatter)
    root.setLevel(numeric_level)


def log_extra(ctx: RunContext | None = None, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {key: "-" for key in _CORRELATION_KEYS}
    if ctx is not None:
        out.update(
            {
                "request_id": ctx.request_id or "-",
                "trace_id": ctx.trace_id or "-",
                "run_id": ctx.run_id or "-",
                "tenant_id": ctx.tenant_id or "default",
                "project": ctx.project or "-",
            }
        )
    for key, value in extra.items():
        safe_key = key if key not in _RESERVED_LOG_ATTRS else f"field_{key}"
        out[safe_key] = value
    return out
