from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Mapping

from .telemetry_envelope import TelemetryEnvelope
from .telemetry_schema import SCHEMA_VERSION, allowed_attribute_keys

USAGEFACT_AUTHORITY_SWITCH_ALLOWED = False
USAGEFACT_SCHEMA_VERSION = "cpv2-p19-r0-usagefact-v1"
DEFAULT_TRANSFORM_VERSION = "cpv2-p19-r0-transform-v1"
DEFAULT_PRICE_VERSION = "shadow-price-v0"
DEFAULT_PRICE_CATALOG_REF = "shadow:unpriced"

SENSITIVE_FIELD_FRAGMENTS: tuple[str, ...] = (
    "prompt",
    "response",
    "tool_args",
    "tool_result",
    "rag_chunk",
    "im_body",
    "im_message",
    "secret",
    "token",
    "credential",
    "password",
    "pii",
    "internal_path",
    "raw_provider",
)


class UsageFactState(StrEnum):
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    QUARANTINED = "quarantined"


class QuarantineReason(StrEnum):
    UNKNOWN_SCHEMA = "unknown_schema"
    INVALID_SCOPE = "invalid_scope"
    MIXED_SCOPE = "mixed_scope"
    SENSITIVE_FIELD = "sensitive_field"
    SOURCE_IDENTITY_COLLISION = "source_identity_collision"
    INVALID_ENVELOPE = "invalid_envelope"
    POISON_MESSAGE = "poison_message"
    MALFORMED_USAGE = "malformed_usage"


@dataclass(frozen=True)
class SourceIdentity:
    source_system: str
    source_event_id: str

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.source_system.strip():
            errors.append("missing_source_system")
        if not self.source_event_id.strip():
            errors.append("missing_source_event_id")
        return errors

    @property
    def key(self) -> tuple[str, str]:
        return (self.source_system, self.source_event_id)


@dataclass(frozen=True)
class UsageFact:
    source_identity: SourceIdentity
    tenant_id: str
    project_id: str
    environment_id: str
    agent_id: str
    revision_id: str
    endpoint_id: str | None
    model: str | None
    input_tokens: int
    output_tokens: int
    total_tokens: int
    price_catalog_ref: str
    source_event_time: datetime
    schema_version: str = USAGEFACT_SCHEMA_VERSION
    source_schema_version: str = SCHEMA_VERSION
    transform_version: str = DEFAULT_TRANSFORM_VERSION
    price_version: str = DEFAULT_PRICE_VERSION
    state: UsageFactState = UsageFactState.ACTIVE
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def validate(self) -> list[str]:
        errors = self.source_identity.validate()
        for field_name in ("tenant_id", "project_id", "environment_id", "agent_id", "revision_id"):
            if _invalid_scope_value(getattr(self, field_name)):
                errors.append(f"invalid_scope:{field_name}")
        if self.input_tokens < 0 or self.output_tokens < 0 or self.total_tokens < 0:
            errors.append("usage_tokens_must_be_non_negative")
        if self.total_tokens < self.input_tokens + self.output_tokens:
            errors.append("total_tokens_less_than_input_plus_output")
        if not self.source_event_time.tzinfo:
            errors.append("source_event_time_must_be_timezone_aware")
        return errors

    @property
    def raw_fact_hash(self) -> str:
        return _stable_hash(
            {
                "source_system": self.source_identity.source_system,
                "source_event_id": self.source_identity.source_event_id,
                "tenant_id": self.tenant_id,
                "project_id": self.project_id,
                "environment_id": self.environment_id,
                "agent_id": self.agent_id,
                "revision_id": self.revision_id,
                "endpoint_id": self.endpoint_id,
                "model": self.model,
                "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens,
                "total_tokens": self.total_tokens,
                "source_event_time": self.source_event_time.isoformat(),
            }
        )

    @property
    def projection_hash(self) -> str:
        return _stable_hash(
            {
                "raw_fact_hash": self.raw_fact_hash,
                "schema_version": self.schema_version,
                "source_schema_version": self.source_schema_version,
                "transform_version": self.transform_version,
                "price_version": self.price_version,
                "price_catalog_ref": self.price_catalog_ref,
            }
        )

    @property
    def scope_day_model_price_key(self) -> tuple[str, str, str, str, str, str]:
        return (
            self.tenant_id,
            self.project_id,
            self.source_event_time.date().isoformat(),
            self.model or "unknown",
            self.price_version,
            self.price_catalog_ref,
        )


@dataclass(frozen=True)
class QuarantineRecord:
    source_identity: SourceIdentity | None
    reason: QuarantineReason
    detail: str
    scope_hint: Mapping[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


def usage_fact_from_envelope(
    envelope: TelemetryEnvelope,
    *,
    source_system: str,
    source_event_id: str,
    transform_version: str = DEFAULT_TRANSFORM_VERSION,
    price_version: str = DEFAULT_PRICE_VERSION,
    price_catalog_ref: str = DEFAULT_PRICE_CATALOG_REF,
) -> UsageFact | QuarantineRecord:
    source_identity = SourceIdentity(source_system=source_system, source_event_id=source_event_id)
    if source_errors := source_identity.validate():
        return QuarantineRecord(source_identity, QuarantineReason.INVALID_SCOPE, ";".join(source_errors))
    if envelope.schema_version != SCHEMA_VERSION:
        return QuarantineRecord(
            source_identity,
            QuarantineReason.UNKNOWN_SCHEMA,
            f"expected={SCHEMA_VERSION};actual={envelope.schema_version}",
            _scope_hint(envelope),
        )
    if envelope_errors := envelope.validate():
        return QuarantineRecord(
            source_identity,
            QuarantineReason.INVALID_ENVELOPE,
            ";".join(envelope_errors),
            _scope_hint(envelope),
        )
    if sensitive := _sensitive_keys(envelope.attributes):
        return QuarantineRecord(
            source_identity,
            QuarantineReason.SENSITIVE_FIELD,
            ",".join(sensitive),
            _scope_hint(envelope),
        )
    for name, value in {
        "tenant_id": envelope.tenant_id,
        "project_id": envelope.project_id,
        "environment_id": envelope.environment_id,
        "agent_id": envelope.agent_id,
        "revision_id": envelope.revision_id,
    }.items():
        if _invalid_scope_value(value):
            return QuarantineRecord(source_identity, QuarantineReason.INVALID_SCOPE, name, _scope_hint(envelope))
    attrs = dict(envelope.attributes)
    token_values, malformed_usage_keys = _parse_usage_tokens(attrs)
    if malformed_usage_keys:
        # Malformed usage numbers must be quarantined, never silently stored as 0.
        return QuarantineRecord(
            source_identity,
            QuarantineReason.MALFORMED_USAGE,
            ",".join(malformed_usage_keys),
            _scope_hint(envelope),
        )
    input_tokens = token_values.get("gen_ai.usage.input_tokens", 0)
    output_tokens = token_values.get("gen_ai.usage.output_tokens", 0)
    total_tokens = token_values.get("gen_ai.usage.total_tokens", input_tokens + output_tokens)
    model = _str(attrs.get("gen_ai.response.model") or attrs.get("gen_ai.request.model"))
    return UsageFact(
        source_identity=source_identity,
        tenant_id=envelope.tenant_id,
        project_id=envelope.project_id,
        environment_id=str(envelope.environment_id),
        agent_id=str(envelope.agent_id),
        revision_id=str(envelope.revision_id),
        endpoint_id=envelope.endpoint_id,
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        price_catalog_ref=price_catalog_ref,
        source_event_time=envelope.timestamp,
        source_schema_version=envelope.schema_version,
        transform_version=transform_version,
        price_version=price_version,
    )


def _invalid_scope_value(value: Any) -> bool:
    text = str(value or "").strip().lower()
    return text in {"", "unknown", "default", "global", "*", "none", "null"}


def _sensitive_keys(attributes: Mapping[str, Any]) -> list[str]:
    found: list[str] = []
    allowed = allowed_attribute_keys(include_content_ref=True)
    for key in attributes:
        if key in allowed:
            continue
        normalized = str(key).lower()
        if any(fragment in normalized for fragment in SENSITIVE_FIELD_FRAGMENTS):
            found.append(str(key))
    return found


def _scope_hint(envelope: TelemetryEnvelope) -> dict[str, Any]:
    return {
        "tenant_id": envelope.tenant_id,
        "project_id": envelope.project_id,
        "environment_id": envelope.environment_id,
        "agent_id": envelope.agent_id,
        "revision_id": envelope.revision_id,
        "endpoint_id": envelope.endpoint_id,
    }


def _stable_hash(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


_USAGE_TOKEN_KEYS: tuple[str, ...] = (
    "gen_ai.usage.input_tokens",
    "gen_ai.usage.output_tokens",
    "gen_ai.usage.total_tokens",
)


def _parse_usage_tokens(attrs: Mapping[str, Any]) -> tuple[dict[str, int], list[str]]:
    """Parse usage token attributes; report malformed keys instead of zero-filling."""

    parsed: dict[str, int] = {}
    malformed: list[str] = []
    for key in _USAGE_TOKEN_KEYS:
        raw = attrs.get(key)
        if raw is None:
            continue
        value = _coerce_token_count(raw)
        if value is None:
            malformed.append(key)
        else:
            parsed[key] = value
    return parsed, malformed


def _coerce_token_count(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        text = value.strip()
        digits = text[1:] if text.startswith("-") else text
        if digits.isdigit():
            return int(text)
    return None


def _str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
