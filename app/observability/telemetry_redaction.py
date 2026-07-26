from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .telemetry_schema import (
    ALLOWED_LOW_CARDINALITY_METRIC_LABELS,
    FORBIDDEN_ATTRIBUTE_KEY_FRAGMENTS,
    HIGH_CARDINALITY_LABEL_KEYS,
    allowed_attribute_keys,
)

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.IGNORECASE)
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)")
# E.164 international phone numbers: "+" followed by 7-15 digits with hard boundaries.
_E164_PHONE_RE = re.compile(r"(?<![\d+])\+\d{7,15}(?!\d)")
# 18-digit Chinese national ID (last digit may be X) with hard boundaries.
_CN_NATIONAL_ID_RE = re.compile(r"(?<![\dXx])\d{17}[\dXx](?![\dXx])")
_SECRET_VALUE_RE = re.compile(
    r"(?:bearer\s+[a-z0-9._~+/=-]{12,}|"
    r"sk-[a-z0-9]{12,}|"
    r"AKIA[0-9A-Z]{12,}|"
    r"gh[pos]_[A-Za-z0-9]{36}|"
    r"xox[abps]-[a-z0-9-]{10,}|"
    r"AIza[0-9A-Za-z_-]{30,}|"
    r"glpat-[A-Za-z0-9_-]{20,}|"
    r"[a-z0-9_-]{24,}\.[a-z0-9_-]{12,}\.[a-z0-9_-]{12,})",
    re.IGNORECASE,
)
# Standalone 32+ char hex blobs (API keys, session secrets, sha-shaped tokens).
_HEX_SECRET_RE = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{32,}(?![0-9a-fA-F])")
# Trace/span/run identifiers are legitimately 16/32-char hex; the standalone hex
# rule must not redact them when they appear under these allowlisted ID keys.
_HEX_ID_EXEMPT_KEYS: frozenset[str] = frozenset(
    {
        "vango.trace.id",
        "vango.span.id",
        "vango.parent_span.id",
        "vango.link_span.ids",
        "vango.run.id",
    }
)
_INTERNAL_PATH_RE = re.compile(
    r"(?:[A-Z]:\\[^:*?\"<>|\r\n]+|/(?:var|etc|home|root|srv|mnt|data)/[^\s]+)",
    re.IGNORECASE,
)


def validate_attribute_payload(
    attributes: Mapping[str, Any] | None,
    *,
    metric_labels: Mapping[str, Any] | None = None,
    include_content_ref: bool = True,
) -> list[str]:
    violations: list[str] = []
    allowed_keys = allowed_attribute_keys(include_content_ref=include_content_ref)
    for key, value in (attributes or {}).items():
        normalized = str(key).lower()
        if key not in allowed_keys:
            violations.append(f"attribute_not_allowlisted:{key}")
        if key not in allowed_keys and any(fragment in normalized for fragment in FORBIDDEN_ATTRIBUTE_KEY_FRAGMENTS):
            violations.append(f"forbidden_attribute_key:{key}")
        if _looks_sensitive_value(value, key=str(key)):
            violations.append(f"forbidden_attribute_value:{key}")
    for key, value in (metric_labels or {}).items():
        normalized = str(key).lower()
        if key not in ALLOWED_LOW_CARDINALITY_METRIC_LABELS:
            violations.append(f"metric_label_not_allowlisted:{key}")
        if normalized in HIGH_CARDINALITY_LABEL_KEYS:
            violations.append(f"high_cardinality_metric_label:{key}")
        if any(fragment in normalized for fragment in FORBIDDEN_ATTRIBUTE_KEY_FRAGMENTS):
            violations.append(f"forbidden_metric_label_key:{key}")
        if _looks_sensitive_value(value):
            violations.append(f"forbidden_metric_label_value:{key}")
    return violations


def filter_allowlisted_attributes(attributes: Mapping[str, Any] | None) -> dict[str, Any]:
    allowed_keys = allowed_attribute_keys(include_content_ref=True)
    return {key: value for key, value in (attributes or {}).items() if key in allowed_keys}


def _looks_sensitive_value(value: Any, *, key: str | None = None) -> bool:
    if value is None:
        return False
    if isinstance(value, (list, tuple, set)):
        return any(_looks_sensitive_value(item, key=key) for item in value)
    if isinstance(value, Mapping):
        return bool(validate_attribute_payload({str(k): v for k, v in value.items()}))
    text = str(value)
    if (
        _EMAIL_RE.search(text)
        or _PHONE_RE.search(text)
        or _E164_PHONE_RE.search(text)
        or _CN_NATIONAL_ID_RE.search(text)
        or _SECRET_VALUE_RE.search(text)
        or _INTERNAL_PATH_RE.search(text)
    ):
        return True
    if key not in _HEX_ID_EXEMPT_KEYS and _HEX_SECRET_RE.search(text):
        return True
    return False
