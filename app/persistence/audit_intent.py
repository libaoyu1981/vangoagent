"""P12 Audit intent/receipt and KMS/WORM readiness contract."""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Mapping


P12_AUDIT_CONTRACT_VERSION = "p12.audit-intent.v1"


class AuditReadinessError(RuntimeError):
    def __init__(self, code: str, detail: str, *, status_code: int = 503):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status_code = status_code


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class KmsWormConfig:
    mode: str
    signer_ref: str | None = None
    anchor_ref: str | None = None
    worm_ref: str | None = None
    object_lock_enabled: bool = False
    non_production: bool = False


def assert_production_kms_worm_ready(config: KmsWormConfig) -> None:
    if config.mode == "production" and (
        config.non_production
        or not config.signer_ref
        or not config.anchor_ref
        or not config.worm_ref
        or not config.object_lock_enabled
    ):
        raise AuditReadinessError(
            "PRODUCTION_KMS_WORM_NOT_READY",
            "production audit requires real KMS/WORM/Object Lock/anchor configuration",
        )


class LocalTestAuditSigner:
    non_production = True
    signature_version = "p12.local-test-hmac-sha256"

    def __init__(self, secret: str = "local-test-only") -> None:
        self.secret = secret

    def sign(self, payload_hash: str) -> str:
        return hmac.new(self.secret.encode("utf-8"), payload_hash.encode("utf-8"), hashlib.sha256).hexdigest()


@dataclass(frozen=True, slots=True)
class AuditIntent:
    intent_id: str
    operation_id: str
    tenant_id: str
    action_code: str
    resource_scope: Mapping[str, Any]
    canonical_body_hash: str
    signer_ref: str
    signature_version: str
    signature: str
    non_production: bool
    created_at: str
    contract_version: str = P12_AUDIT_CONTRACT_VERSION

    def public(self) -> dict[str, Any]:
        return {
            "intent_id": self.intent_id,
            "operation_id": self.operation_id,
            "tenant_id": self.tenant_id,
            "action_code": self.action_code,
            "resource_scope": dict(self.resource_scope),
            "canonical_body_hash": self.canonical_body_hash,
            "signer_ref": self.signer_ref,
            "signature_version": self.signature_version,
            "signature_present": bool(self.signature),
            "non_production": self.non_production,
            "created_at": self.created_at,
            "contract_version": self.contract_version,
        }


@dataclass(frozen=True, slots=True)
class AuditReceipt:
    receipt_id: str
    intent_id: str
    operation_id: str
    result_hash: str
    new_version: str | None
    created_at: str
    contract_version: str = "p12.audit-receipt.v1"

    def public(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "intent_id": self.intent_id,
            "operation_id": self.operation_id,
            "result_hash": self.result_hash,
            "new_version": self.new_version,
            "created_at": self.created_at,
            "contract_version": self.contract_version,
        }


def create_audit_intent(
    *,
    operation_id: str,
    tenant_id: str,
    action_code: str,
    resource_scope: Mapping[str, Any],
    canonical_body: Mapping[str, Any],
    signer: LocalTestAuditSigner,
    signer_ref: str = "local-test-signer",
) -> AuditIntent:
    body_hash = _digest(canonical_body)
    return AuditIntent(
        intent_id=f"audit-intent-{operation_id}",
        operation_id=operation_id,
        tenant_id=tenant_id,
        action_code=action_code,
        resource_scope=dict(resource_scope),
        canonical_body_hash=body_hash,
        signer_ref=signer_ref,
        signature_version=signer.signature_version,
        signature=signer.sign(body_hash),
        non_production=bool(getattr(signer, "non_production", True)),
        created_at=_now(),
    )


def create_audit_receipt(
    *,
    intent: AuditIntent,
    result_summary: Mapping[str, Any],
    new_version: str | None = None,
) -> AuditReceipt:
    return AuditReceipt(
        receipt_id=f"audit-receipt-{intent.operation_id}",
        intent_id=intent.intent_id,
        operation_id=intent.operation_id,
        result_hash=_digest(result_summary),
        new_version=new_version,
        created_at=_now(),
    )
