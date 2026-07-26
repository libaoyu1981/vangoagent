"""P11 opaque MAC-signed cursor tokens bound to subject/scope/filter/sort."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Mapping

from app.gateway.resource_scope import ResourceScope
from app.persistence.capabilities import P11_REPOSITORY_CONTRACT_VERSION


class CursorError(ValueError):
    def __init__(self, code: str, detail: str, *, status_code: int = 400):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status_code = status_code

    def public(self, *, request_id: str | None = None) -> dict[str, object]:
        return {
            "type": "about:blank",
            "title": self.code,
            "status": self.status_code,
            "detail": self.detail,
            "request_id": request_id,
        }


def _b64_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _scope_mapping(scope: ResourceScope | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(scope, ResourceScope):
        return scope.normalized()
    return {str(key): scope.get(key) for key in sorted(scope)}


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class CursorBinding:
    subject_id: str
    credential_or_capability_version: str
    resource_scope: dict[str, Any]
    effective_filter_digest: str
    sort: tuple[str, ...]
    as_of: str
    tie_breaker: str
    contract_version: str
    issued_at: str
    expires_at: str

    def payload(self) -> dict[str, Any]:
        return {
            "subject_id": self.subject_id,
            "credential_or_capability_version": self.credential_or_capability_version,
            "resource_scope": self.resource_scope,
            "effective_filter_digest": self.effective_filter_digest,
            "sort": list(self.sort),
            "as_of": self.as_of,
            "tie_breaker": self.tie_breaker,
            "contract_version": self.contract_version,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "CursorBinding":
        return cls(
            subject_id=str(payload.get("subject_id") or ""),
            credential_or_capability_version=str(payload.get("credential_or_capability_version") or ""),
            resource_scope=dict(payload.get("resource_scope") or {}),
            effective_filter_digest=str(payload.get("effective_filter_digest") or ""),
            sort=tuple(str(item) for item in (payload.get("sort") or ())),
            as_of=str(payload.get("as_of") or ""),
            tie_breaker=str(payload.get("tie_breaker") or ""),
            contract_version=str(payload.get("contract_version") or ""),
            issued_at=str(payload.get("issued_at") or ""),
            expires_at=str(payload.get("expires_at") or ""),
        )


class CursorCodec:
    def __init__(
        self,
        secret: str | bytes,
        *,
        ttl: timedelta = timedelta(minutes=15),
        contract_version: str = P11_REPOSITORY_CONTRACT_VERSION,
    ) -> None:
        if not secret:
            raise ValueError("cursor signing secret is required")
        self.secret = secret.encode("utf-8") if isinstance(secret, str) else secret
        self.ttl = ttl
        self.contract_version = contract_version

    def new_binding(
        self,
        *,
        subject_id: str,
        credential_or_capability_version: str,
        resource_scope: ResourceScope | Mapping[str, Any],
        effective_filter_digest: str,
        sort: tuple[str, ...],
        as_of: str,
        tie_breaker: str,
        now: datetime | None = None,
    ) -> CursorBinding:
        now = now or _utc_now()
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        return CursorBinding(
            subject_id=subject_id,
            credential_or_capability_version=credential_or_capability_version,
            resource_scope=_scope_mapping(resource_scope),
            effective_filter_digest=effective_filter_digest,
            sort=tuple(sort),
            as_of=as_of,
            tie_breaker=tie_breaker,
            contract_version=self.contract_version,
            issued_at=now.isoformat(),
            expires_at=(now + self.ttl).isoformat(),
        )

    def encode(self, binding: CursorBinding) -> str:
        payload = _canonical_json(binding.payload()).encode("utf-8")
        payload_b64 = _b64_encode(payload)
        signature = hmac.new(self.secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        return f"p11.{payload_b64}.{_b64_encode(signature)}"

    def decode(self, token: str) -> CursorBinding:
        parts = str(token or "").split(".")
        if len(parts) != 3 or parts[0] != "p11":
            raise CursorError("CURSOR_INVALID", "cursor token is malformed", status_code=400)
        payload_b64, signature_b64 = parts[1], parts[2]
        expected = hmac.new(self.secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        try:
            actual = _b64_decode(signature_b64)
        except Exception as exc:  # pragma: no cover - defensive corruption path
            raise CursorError("CURSOR_INVALID", "cursor signature is malformed", status_code=400) from exc
        if not hmac.compare_digest(expected, actual):
            raise CursorError("CURSOR_TAMPERED", "cursor signature does not match", status_code=400)
        try:
            payload = json.loads(_b64_decode(payload_b64).decode("utf-8"))
        except Exception as exc:
            raise CursorError("CURSOR_INVALID", "cursor payload is malformed", status_code=400) from exc
        return CursorBinding.from_payload(payload)

    def decode_and_validate(
        self,
        token: str,
        *,
        expected_subject_id: str,
        expected_credential_or_capability_version: str,
        expected_resource_scope: ResourceScope | Mapping[str, Any],
        expected_effective_filter_digest: str,
        expected_sort: tuple[str, ...],
        now: datetime | None = None,
    ) -> CursorBinding:
        binding = self.decode(token)
        if binding.contract_version != self.contract_version:
            raise CursorError("CURSOR_CONTRACT_VERSION_MISMATCH", "cursor contract version mismatch", status_code=400)
        expires_at = datetime.fromisoformat(binding.expires_at)
        now = now or _utc_now()
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        if expires_at <= now:
            raise CursorError("CURSOR_EXPIRED", "cursor token has expired", status_code=400)
        if binding.subject_id != expected_subject_id:
            raise CursorError("CURSOR_SUBJECT_MISMATCH", "cursor subject does not match request", status_code=403)
        if binding.credential_or_capability_version != expected_credential_or_capability_version:
            raise CursorError(
                "CURSOR_CAPABILITY_VERSION_MISMATCH",
                "cursor capability version does not match request",
                status_code=403,
            )
        if binding.resource_scope != _scope_mapping(expected_resource_scope):
            raise CursorError("CURSOR_SCOPE_MISMATCH", "cursor resource scope does not match request", status_code=403)
        if binding.effective_filter_digest != expected_effective_filter_digest:
            raise CursorError("CURSOR_FILTER_MISMATCH", "cursor filter does not match request", status_code=400)
        if binding.sort != tuple(expected_sort):
            raise CursorError("CURSOR_SORT_MISMATCH", "cursor sort does not match request", status_code=400)
        return binding
