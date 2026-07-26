from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from vango_harness.secrets.ref import parse_secret_ref
from vango_harness.secrets.resolver import SecretResolver


class ImSecurityError(ValueError):
    pass


def header(headers: dict[str, str], name: str) -> str:
    lowered = name.lower()
    for key, value in headers.items():
        if key.lower() == lowered:
            return str(value or "")
    return ""


def require_secret_ref(value: str, name: str) -> None:
    if parse_secret_ref(str(value or "").strip()) is None:
        raise ImSecurityError(f"{name}_must_be_secretref")


def resolve_secret(value: str, *, resolver: SecretResolver | None = None, name: str = "secret") -> str:
    ref = parse_secret_ref(str(value or "").strip())
    if ref is None:
        raise ImSecurityError(f"{name}_must_be_secretref")
    secret = (resolver or SecretResolver()).resolve_ref(ref).value
    if not secret:
        raise ImSecurityError(f"{name}_missing")
    return secret


def parse_json_body(body: bytes) -> dict[str, Any]:
    try:
        payload = json.loads((body or b"{}").decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ImSecurityError("json_body_invalid") from exc
    if not isinstance(payload, dict):
        raise ImSecurityError("json_body_must_be_object")
    return payload


def verify_timestamp(ts_raw: str, *, window_seconds: int = 300) -> int:
    if not ts_raw:
        raise ImSecurityError("timestamp_required")
    try:
        ts = int(ts_raw)
    except ValueError as exc:
        raise ImSecurityError("timestamp_invalid") from exc
    if abs(int(time.time()) - ts) > max(30, min(int(window_seconds or 300), 3600)):
        raise ImSecurityError("timestamp_outside_window")
    return ts


def timing_safe_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(str(left or ""), str(right or ""))


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw or b"").hexdigest()


def base64_decode(value: str) -> bytes:
    try:
        return base64.b64decode(value)
    except Exception as exc:
        raise ImSecurityError("base64_invalid") from exc
