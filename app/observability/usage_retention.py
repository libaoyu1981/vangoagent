from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

RETENTION_SCHEMA_VERSION = "cpv2-p20-r0-retention-v1"


class UsageDataClass(StrEnum):
    RAW_USAGE_FACT = "raw_usage_fact"
    ROLLUP = "rollup"
    BACKUP = "backup"
    DLQ = "dlq"
    QUARANTINE = "quarantine"
    AUDIT = "audit"


class RetentionAction(StrEnum):
    KEEP = "keep"
    DELETE = "delete"
    SHORTEN = "shorten"


class RetentionDisposition(StrEnum):
    ALLOWED = "allowed"
    BLOCKED_LEGAL_HOLD = "blocked_legal_hold"
    QUARANTINE_UNKNOWN_POLICY = "quarantine_unknown_policy"
    BLOCKED_AUDIT_HASH_CHAIN = "blocked_audit_hash_chain"


@dataclass(frozen=True)
class UsageRetentionPolicy:
    data_class: UsageDataClass
    retention_days: int
    residency: str
    classification: str
    legal_hold: bool = False
    delete_sla_days: int | None = None
    policy_version: str = RETENTION_SCHEMA_VERSION


@dataclass(frozen=True)
class RetentionDecision:
    disposition: RetentionDisposition
    action: RetentionAction
    data_class: UsageDataClass
    reason: str
    eligible_at: datetime | None = None
    policy_version: str = RETENTION_SCHEMA_VERSION


def evaluate_retention(
    policy: UsageRetentionPolicy,
    *,
    record_time: datetime,
    now: datetime | None = None,
    requested_action: RetentionAction = RetentionAction.DELETE,
) -> RetentionDecision:
    """Evaluate P20 retention/delete proof without mutating data."""

    effective_now = _ensure_aware(now or datetime.now(UTC))
    effective_record_time = _ensure_aware(record_time)
    if _unknown(policy.residency) or _unknown(policy.classification):
        return RetentionDecision(
            disposition=RetentionDisposition.QUARANTINE_UNKNOWN_POLICY,
            action=requested_action,
            data_class=policy.data_class,
            reason="unknown_residency_or_classification",
        )
    if policy.legal_hold:
        return RetentionDecision(
            disposition=RetentionDisposition.BLOCKED_LEGAL_HOLD,
            action=requested_action,
            data_class=policy.data_class,
            reason="legal_hold_blocks_delete_or_retention_shortening",
        )
    if policy.data_class == UsageDataClass.AUDIT and requested_action in {RetentionAction.DELETE, RetentionAction.SHORTEN}:
        return RetentionDecision(
            disposition=RetentionDisposition.BLOCKED_AUDIT_HASH_CHAIN,
            action=requested_action,
            data_class=policy.data_class,
            reason="audit_hash_chain_must_not_be_rewritten_by_usage_retention",
        )
    eligible_at = effective_record_time + timedelta(days=policy.retention_days)
    if requested_action == RetentionAction.KEEP or effective_now < eligible_at:
        return RetentionDecision(
            disposition=RetentionDisposition.ALLOWED,
            action=RetentionAction.KEEP,
            data_class=policy.data_class,
            reason="retain_until_policy_window_expires",
            eligible_at=eligible_at,
        )
    return RetentionDecision(
        disposition=RetentionDisposition.ALLOWED,
        action=requested_action,
        data_class=policy.data_class,
        reason="retention_window_expired",
        eligible_at=eligible_at,
    )


def _unknown(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"", "unknown", "default", "global", "null", "none", "*"}


def _ensure_aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)
