"""Audit hash-chain and HMAC helpers shared by SQLite and PG repositories."""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime

HMAC_VERSION = "hmac-sha256-v1"


def finalize_audit_verification(result: dict, hmac_secret: str | None) -> dict:
    """Apply the Control Plane's proof policy to a chain verification result.

    A hash chain without an independently held signing key can detect ordinary
    corruption but cannot prove that a privileged writer did not rewrite the
    entire chain.  Expose that distinction explicitly and never report it as a
    passing audit verification.
    """
    integrity_ok = bool(result.get("ok"))
    result["integrity_ok"] = integrity_ok
    if not hmac_secret:
        result["ok"] = False
        result["verification_status"] = "unverifiable"
        result.setdefault("reason", "audit_hmac_unconfigured")
        return result
    if int(result.get("signature_legacy") or 0) > 0:
        result["ok"] = False
        result["verification_status"] = "unverifiable"
        result.setdefault("reason", "audit_signature_missing_for_legacy_records")
        return result
    result["verification_status"] = "verified" if integrity_ok else "invalid"
    return result


def chain_hash(body: str, prev_hash: str | None) -> str:
    return hashlib.sha256((body + (prev_hash or "")).encode("utf-8")).hexdigest()


def chain_date_from_ts(ts: str | None) -> str:
    if isinstance(ts, str) and len(ts) >= 10:
        prefix = ts[:10]
        try:
            datetime.strptime(prefix, "%Y-%m-%d")
            return prefix
        except ValueError:
            pass
    return datetime.now().date().isoformat()


def _signature_payload(
    *,
    tenant_id: str,
    chain_date: str,
    body: str,
    prev_hash: str,
    hash_value: str,
    signature_version: str,
) -> str:
    return json.dumps(
        {
            "tenant_id": tenant_id or "default",
            "chain_date": chain_date,
            "body": body,
            "prev_hash": prev_hash or "",
            "hash": hash_value,
            "signature_version": signature_version,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def sign_audit_record(
    secret: str | None,
    *,
    tenant_id: str,
    chain_date: str,
    body: str,
    prev_hash: str,
    hash_value: str,
    signature_version: str = HMAC_VERSION,
) -> str | None:
    if not secret:
        return None
    payload = _signature_payload(
        tenant_id=tenant_id,
        chain_date=chain_date,
        body=body,
        prev_hash=prev_hash,
        hash_value=hash_value,
        signature_version=signature_version,
    )
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_audit_signature(
    secret: str | None,
    *,
    tenant_id: str,
    chain_date: str,
    body: str,
    prev_hash: str,
    hash_value: str,
    signature: str | None,
    signature_version: str | None,
) -> bool:
    if not secret or not signature or signature_version != HMAC_VERSION:
        return False
    expected = sign_audit_record(
        secret,
        tenant_id=tenant_id,
        chain_date=chain_date,
        body=body,
        prev_hash=prev_hash,
        hash_value=hash_value,
        signature_version=signature_version,
    )
    return bool(expected) and hmac.compare_digest(expected, signature)
