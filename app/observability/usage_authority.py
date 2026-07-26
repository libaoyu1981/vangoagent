from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from enum import StrEnum

from .usage_rollup import UsageRollupBucket

USAGE_AUTHORITY_SWITCH_ALLOWED = False
PRODUCTION_RESTORE_ALLOWED = False
PRODUCTION_CAPACITY_COMMITMENT = False


class RoundingPolicy(StrEnum):
    HALF_UP = "half_up"


@dataclass(frozen=True)
class PriceCatalogEntry:
    price_catalog_ref: str
    model: str
    currency: str
    exchange_rate_date: date
    input_minor_per_1k: Decimal
    output_minor_per_1k: Decimal
    owner: str
    rounding_policy: RoundingPolicy = RoundingPolicy.HALF_UP


@dataclass(frozen=True)
class CostProjection:
    price_catalog_ref: str
    currency: str
    exchange_rate_date: str
    input_minor_units: int
    output_minor_units: int
    total_minor_units: int
    rounding_policy: RoundingPolicy


@dataclass(frozen=True)
class CutoverPreparation:
    status: str
    authority_switch_allowed: bool
    production_restore_allowed: bool
    old_usage_ledger_remains_authoritative: bool
    stop_settlement_required: bool
    reason: str


@dataclass(frozen=True)
class HeadroomBenchmarkResult:
    sample_size: int
    qps: float
    p95_ms: float
    p99_ms: float
    storage_bytes: int
    unit_cost_minor: int
    two_x_headroom_claimed_for_production: bool
    status: str


def project_rollup_cost(bucket: UsageRollupBucket, price: PriceCatalogEntry) -> CostProjection:
    if bucket.key.price_catalog_ref != price.price_catalog_ref:
        raise ValueError("price_catalog_ref_mismatch")
    if bucket.key.model != price.model:
        raise ValueError("price_model_mismatch")
    input_minor = _minor_units(bucket.input_tokens, price.input_minor_per_1k)
    output_minor = _minor_units(bucket.output_tokens, price.output_minor_per_1k)
    return CostProjection(
        price_catalog_ref=price.price_catalog_ref,
        currency=price.currency,
        exchange_rate_date=price.exchange_rate_date.isoformat(),
        input_minor_units=input_minor,
        output_minor_units=output_minor,
        total_minor_units=input_minor + output_minor,
        rounding_policy=price.rounding_policy,
    )


def prepare_cutover_request(*, dual_read_compare_passed: bool) -> CutoverPreparation:
    return CutoverPreparation(
        status="plan_only",
        authority_switch_allowed=False,
        production_restore_allowed=False,
        old_usage_ledger_remains_authoritative=True,
        stop_settlement_required=dual_read_compare_passed,
        reason="P20 prepares evidence only; authority switch requires separate production change",
    )


def synthetic_headroom_benchmark(
    *,
    sample_size: int,
    qps: float,
    p95_ms: float,
    p99_ms: float,
    storage_bytes: int,
    unit_cost_minor: int,
) -> HeadroomBenchmarkResult:
    status = "non_production_envelope"
    if sample_size not in {100, 1000, 10000, 100000}:
        status = "non_production_custom_sample"
    return HeadroomBenchmarkResult(
        sample_size=sample_size,
        qps=qps,
        p95_ms=p95_ms,
        p99_ms=p99_ms,
        storage_bytes=storage_bytes,
        unit_cost_minor=unit_cost_minor,
        two_x_headroom_claimed_for_production=False,
        status=status,
    )


def _minor_units(tokens: int, minor_per_1k: Decimal) -> int:
    value = (Decimal(tokens) / Decimal(1000)) * minor_per_1k
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
