from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

_SECRET_KEY_RE = re.compile(r"(api[_-]?key|token|secret|password|credential|authorization)", re.I)
_BEARER_RE = re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+", re.I)


def redact_text(text: str, secrets: list[str] | tuple[str, ...] = ()) -> str:
    out = str(text)
    for secret in secrets:
        if secret:
            out = out.replace(secret, "<redacted>")
    return _BEARER_RE.sub("Bearer <redacted>", out)


def redact_mapping(value: Any, secrets: list[str] | tuple[str, ...] = ()) -> Any:
    if isinstance(value, Mapping):
        out = {}
        for key, item in value.items():
            if _SECRET_KEY_RE.search(str(key)):
                out[key] = "<redacted>"
            else:
                out[key] = redact_mapping(item, secrets)
        return out
    if isinstance(value, list):
        return [redact_mapping(item, secrets) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_mapping(item, secrets) for item in value)
    if isinstance(value, str):
        return redact_text(value, secrets)
    return value


def redacted_json(value: Any, secrets: list[str] | tuple[str, ...] = ()) -> str:
    return json.dumps(redact_mapping(value, secrets), ensure_ascii=False, sort_keys=True)
