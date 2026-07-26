from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Iterable

from .usage_fact import UsageFact

USAGE_ROLLUP_SCHEMA_VERSION = "cpv2-p20-r0-rollup-v1"
USAGE_ROLLUP_TRANSFORM_VERSION = "cpv2-p20-r0-transform-v1"


class BucketGranularity(StrEnum):
    MINUTE = "minute"
    HOUR = "hour"


class RollupState(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    STALE = "stale"
    SEALED = "sealed"


@dataclass(frozen=True)
class RollupBucketKey:
    tenant_id: str
    project_id: str
    environment_id: str
    agent_id: str
    revision_id: str
    endpoint_id: str | None
    model: str
    bucket_start: datetime
    granularity: BucketGranularity
    schema_version: str
    transform_version: str
    price_version: str
    price_catalog_ref: str
    currency: str
    exchange_rate_date: str
    allocation_tags: tuple[tuple[str, str], ...] = ()

    @property
    def identity(self) -> tuple[Any, ...]:
        return (
            self.tenant_id,
            self.project_id,
            self.environment_id,
            self.agent_id,
            self.revision_id,
            self.endpoint_id,
            self.model,
            self.bucket_start.isoformat(),
            self.granularity.value,
            self.schema_version,
            self.transform_version,
            self.price_version,
            self.price_catalog_ref,
            self.currency,
            self.exchange_rate_date,
            self.allocation_tags,
        )


@dataclass(frozen=True)
class UsageRollupBucket:
    key: RollupBucketKey
    event_count: int
    input_tokens: int
    output_tokens: int
    total_tokens: int
    duplicate_count: int
    unmapped_count: int
    source_watermark: datetime | None
    as_of: datetime
    coverage: float
    sample_count: int
    denominator: int
    lag_seconds: float | None
    state: RollupState
    partial_reason: str | None = None

    @property
    def projection_hash(self) -> str:
        payload = {
            "key": self.key.identity,
            "event_count": self.event_count,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "duplicate_count": self.duplicate_count,
            "unmapped_count": self.unmapped_count,
            "source_watermark": self.source_watermark.isoformat() if self.source_watermark else None,
            "as_of": self.as_of.isoformat(),
            "coverage": self.coverage,
            "sample_count": self.sample_count,
            "denominator": self.denominator,
            "lag_seconds": self.lag_seconds,
            "state": self.state.value,
            "partial_reason": self.partial_reason,
        }
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class RollupReconciliationResult:
    bucket_count: int
    detail_event_count: int
    rollup_event_count: int
    detail_total_tokens: int
    rollup_total_tokens: int
    duplicate_count: int
    difference_count: int
    status: str


def build_rollup_buckets(
    facts: Iterable[UsageFact],
    *,
    granularity: BucketGranularity,
    as_of: datetime | None = None,
    denominator_by_bucket: dict[tuple[Any, ...], int] | None = None,
    sealed_before: datetime | None = None,
    currency: str = "USD",
    exchange_rate_date: str | None = None,
    allocation_tags: dict[str, str] | None = None,
) -> list[UsageRollupBucket]:
    """Build deterministic local rollup buckets from UsageFact detail.

    This is P20-R0 contract proof only. It does not write to production storage
    and does not promote UsageFact to billing/quota/cost authority.
    """

    effective_as_of = _ensure_aware(as_of or datetime.now(UTC))
    tags = tuple(sorted((allocation_tags or {}).items()))
    grouped: dict[RollupBucketKey, list[UsageFact]] = {}
    duplicate_counts: dict[RollupBucketKey, int] = {}
    seen_by_bucket: dict[RollupBucketKey, set[tuple[str, str]]] = {}
    for fact in sorted(facts, key=lambda item: (item.source_event_time, item.source_identity.key)):
        bucket_start = _bucket_start(fact.source_event_time, granularity)
        key = RollupBucketKey(
            tenant_id=fact.tenant_id,
            project_id=fact.project_id,
            environment_id=fact.environment_id,
            agent_id=fact.agent_id,
            revision_id=fact.revision_id,
            endpoint_id=fact.endpoint_id,
            model=fact.model or "unknown",
            bucket_start=bucket_start,
            granularity=granularity,
            schema_version=USAGE_ROLLUP_SCHEMA_VERSION,
            transform_version=USAGE_ROLLUP_TRANSFORM_VERSION,
            price_version=fact.price_version,
            price_catalog_ref=fact.price_catalog_ref,
            currency=currency,
            exchange_rate_date=exchange_rate_date or fact.source_event_time.date().isoformat(),
            allocation_tags=tags,
        )
        seen = seen_by_bucket.setdefault(key, set())
        if fact.source_identity.key in seen:
            duplicate_counts[key] = duplicate_counts.get(key, 0) + 1
            continue
        seen.add(fact.source_identity.key)
        grouped.setdefault(key, []).append(fact)

    buckets: list[UsageRollupBucket] = []
    for key in sorted(grouped, key=lambda item: item.identity):
        bucket_facts = grouped[key]
        sample_count = len(bucket_facts)
        denominator = _denominator_for(key, sample_count, denominator_by_bucket)
        coverage = 1.0 if denominator <= 0 else min(sample_count / denominator, 1.0)
        source_watermark = max(fact.source_event_time for fact in bucket_facts)
        state, reason = _state_for_bucket(
            key=key,
            sample_count=sample_count,
            denominator=denominator,
            source_watermark=source_watermark,
            as_of=effective_as_of,
            sealed_before=sealed_before,
        )
        buckets.append(
            UsageRollupBucket(
                key=key,
                event_count=sample_count,
                input_tokens=sum(fact.input_tokens for fact in bucket_facts),
                output_tokens=sum(fact.output_tokens for fact in bucket_facts),
                total_tokens=sum(fact.total_tokens for fact in bucket_facts),
                duplicate_count=duplicate_counts.get(key, 0),
                unmapped_count=0,
                source_watermark=source_watermark,
                as_of=effective_as_of,
                coverage=coverage,
                sample_count=sample_count,
                denominator=denominator,
                lag_seconds=max((effective_as_of - source_watermark).total_seconds(), 0.0),
                state=state,
                partial_reason=reason,
            )
        )
    return buckets


def reconcile_detail_to_rollup(facts: Iterable[UsageFact], buckets: Iterable[UsageRollupBucket]) -> RollupReconciliationResult:
    fact_list = list(facts)
    bucket_list = list(buckets)
    detail_source_count = len({fact.source_identity.key for fact in fact_list})
    rollup_event_count = sum(bucket.event_count for bucket in bucket_list)
    detail_total_tokens = _deduped_total_tokens(fact_list)
    rollup_total_tokens = sum(bucket.total_tokens for bucket in bucket_list)
    difference_count = int(detail_source_count != rollup_event_count) + int(detail_total_tokens != rollup_total_tokens)
    return RollupReconciliationResult(
        bucket_count=len(bucket_list),
        detail_event_count=detail_source_count,
        rollup_event_count=rollup_event_count,
        detail_total_tokens=detail_total_tokens,
        rollup_total_tokens=rollup_total_tokens,
        duplicate_count=sum(bucket.duplicate_count for bucket in bucket_list),
        difference_count=difference_count,
        status="matched" if difference_count == 0 else "drift",
    )


def _bucket_start(value: datetime, granularity: BucketGranularity) -> datetime:
    aware = _ensure_aware(value)
    if granularity == BucketGranularity.MINUTE:
        return aware.replace(second=0, microsecond=0)
    return aware.replace(minute=0, second=0, microsecond=0)


def _ensure_aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _denominator_for(
    key: RollupBucketKey,
    sample_count: int,
    denominator_by_bucket: dict[tuple[Any, ...], int] | None,
) -> int:
    if not denominator_by_bucket:
        return sample_count
    return max(int(denominator_by_bucket.get(key.identity, sample_count)), sample_count)


def _state_for_bucket(
    *,
    key: RollupBucketKey,
    sample_count: int,
    denominator: int,
    source_watermark: datetime,
    as_of: datetime,
    sealed_before: datetime | None,
) -> tuple[RollupState, str | None]:
    if sealed_before and key.bucket_start < sealed_before:
        return RollupState.SEALED, None
    if denominator > sample_count:
        return RollupState.PARTIAL, "source_coverage_partial"
    if as_of - source_watermark > timedelta(hours=1):
        return RollupState.STALE, "source_watermark_stale"
    return RollupState.COMPLETE, None


def _deduped_total_tokens(facts: list[UsageFact]) -> int:
    seen: set[tuple[str, str]] = set()
    total = 0
    for fact in sorted(facts, key=lambda item: (item.source_event_time, item.source_identity.key)):
        if fact.source_identity.key in seen:
            continue
        seen.add(fact.source_identity.key)
        total += fact.total_tokens
    return total
