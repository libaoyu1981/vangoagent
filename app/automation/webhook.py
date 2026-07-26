from __future__ import annotations

import hmac
import time
from hashlib import sha256
from typing import Any

from vango_harness.secrets.ref import parse_secret_ref
from vango_harness.secrets.resolver import SecretResolver


class WebhookVerifier:
    def __init__(self, store, resolver: SecretResolver | None = None):
        self.store = store
        self.resolver = resolver or SecretResolver()

    def verify(self, mapping: dict[str, Any], *, headers: dict[str, str], body: bytes) -> dict[str, Any]:
        spec = mapping.get("spec") or {}
        if not mapping.get("enabled") or mapping.get("status") != "enabled":
            raise ValueError("webhook_not_enabled")
        contract = str(spec.get("provider_contract") or "vango-hmac-sha256-v2")
        if contract != "vango-hmac-sha256-v2" and not bool(spec.get("allow_legacy_signature_v1")):
            raise ValueError("provider_contract_unsupported")
        content_type = _header(headers, "content-type").lower()
        if content_type and "application/json" not in content_type:
            raise ValueError("content_type_invalid")
        delivery_id = _header(headers, "x-vango-delivery-id") or _header(headers, "x-request-id")
        if not delivery_id:
            raise ValueError("delivery_id_required")
        nonce = _header(headers, "x-vango-nonce")
        if contract == "vango-hmac-sha256-v2" and not nonce:
            raise ValueError("nonce_required")
        self._verify_token(spec, headers)
        self._verify_signature(spec, headers, body, delivery_id=delivery_id, nonce=nonce, contract=contract)
        if not self.store.remember_delivery(
            mapping["mapping_id"],
            delivery_id,
            nonce=nonce,
            ttl_seconds=int(spec.get("replay_window_seconds") or 300),
        ):
            raise ValueError("replay_detected")
        return {
            "delivery_id": delivery_id,
            "nonce_included": bool(nonce),
            "provider_contract": contract,
            "mapping_id": mapping["mapping_id"],
            "payload_untrusted": True,
            "content_included": False,
        }

    def _verify_token(self, spec: dict[str, Any], headers: dict[str, str]) -> None:
        token_ref = str(spec.get("token_ref") or "").strip()
        if not token_ref:
            raise ValueError("token_ref_required")
        ref = parse_secret_ref(token_ref)
        if ref is None:
            raise ValueError("token_ref_must_be_secretref")
        expected = self.resolver.resolve_ref(ref).value
        if not expected:
            raise ValueError("token_secret_missing")
        token = _header(headers, "x-vango-hook-token")
        if not token:
            auth = _header(headers, "authorization")
            if auth.lower().startswith("bearer "):
                token = auth[7:].strip()
        if not token or not hmac.compare_digest(token, expected):
            raise ValueError("token_invalid")

    def _verify_signature(
        self,
        spec: dict[str, Any],
        headers: dict[str, str],
        body: bytes,
        *,
        delivery_id: str,
        nonce: str,
        contract: str,
    ) -> None:
        secret_ref = str(spec.get("signing_secret_ref") or "").strip()
        if not secret_ref:
            raise ValueError("signing_secret_ref_required")
        ref = parse_secret_ref(secret_ref)
        if ref is None:
            raise ValueError("signing_secret_ref_must_be_secretref")
        secret = self.resolver.resolve_ref(ref).value
        if not secret:
            raise ValueError("signing_secret_missing")
        ts_raw = _header(headers, "x-vango-timestamp")
        if not ts_raw:
            raise ValueError("timestamp_required")
        try:
            ts = int(ts_raw)
        except ValueError as exc:
            raise ValueError("timestamp_invalid") from exc
        window = int(spec.get("replay_window_seconds") or 300)
        if abs(int(time.time()) - ts) > max(30, min(window, 3600)):
            raise ValueError("timestamp_outside_window")
        supplied = _header(headers, "x-vango-signature")
        if not supplied:
            raise ValueError("signature_required")
        if contract == "vango-hmac-sha256-v2":
            signed = (
                ts_raw.encode("utf-8")
                + b"."
                + nonce.encode("utf-8")
                + b"."
                + delivery_id.encode("utf-8")
                + b"."
                + body
            )
        else:
            signed = ts_raw.encode("utf-8") + b"." + body
        expected = hmac.new(secret.encode("utf-8"), signed, sha256).hexdigest()
        normalized = supplied.removeprefix("sha256=").strip()
        if not hmac.compare_digest(normalized, expected):
            raise ValueError("signature_invalid")


def _header(headers: dict[str, str], name: str) -> str:
    lowered = name.lower()
    for key, value in headers.items():
        if key.lower() == lowered:
            return str(value or "")
    return ""
