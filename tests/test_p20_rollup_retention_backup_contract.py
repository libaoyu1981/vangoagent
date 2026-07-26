from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.observability.usage_authority import (
    USAGE_AUTHORITY_SWITCH_ALLOWED,
    PriceCatalogEntry,
    prepare_cutover_request,
    project_rollup_cost,
    synthetic_headroom_benchmark,
)
from app.observability.usage_fact import SourceIdentity, UsageFact
from app.observability.usage_retention import (
    RetentionAction,
    RetentionDisposition,
    UsageDataClass,
    UsageRetentionPolicy,
    evaluate_retention,
)
from app.observability.usage_rollup import (
    BucketGranularity,
    RollupState,
    build_rollup_buckets,
    reconcile_detail_to_rollup,
)
from app.persistence.usage_backup_repo import (
    BackupTargetType,
    UsageBackupTarget,
    create_usage_backup_manifest,
    plan_restore,
    verify_restore,
)
from app.persistence.usage_rollup_repo import InMemoryUsageRollupRepository, RollupWriteStatus


def _fact(
    event_id: str,
    *,
    when: datetime,
    input_tokens: int = 10,
    output_tokens: int = 20,
    total_tokens: int = 30,
    project_id: str = "project-biao",
) -> UsageFact:
    return UsageFact(
        source_identity=SourceIdentity("p19-test", event_id),
        tenant_id="tenant-a",
        project_id=project_id,
        environment_id="env-dev",
        agent_id="agent-a",
        revision_id="rev-a",
        endpoint_id="endpoint-a",
        model="gpt-test",
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        price_catalog_ref="price:gpt-test:v1",
        source_event_time=when,
        price_version="price-v1",
    )


def test_minute_hour_rollup_is_idempotent_and_reconciles_detail() -> None:
    base = datetime(2026, 7, 12, 10, 1, 30, tzinfo=UTC)
    facts = [
        _fact("evt-2", when=base + timedelta(seconds=20), input_tokens=5, output_tokens=15, total_tokens=20),
        _fact("evt-1", when=base, input_tokens=10, output_tokens=20, total_tokens=30),
        _fact("evt-1", when=base, input_tokens=10, output_tokens=20, total_tokens=30),
    ]

    minute = build_rollup_buckets(facts, granularity=BucketGranularity.MINUTE, as_of=base + timedelta(minutes=2))
    hour = build_rollup_buckets(facts, granularity=BucketGranularity.HOUR, as_of=base + timedelta(minutes=2))

    assert len(minute) == 1
    assert len(hour) == 1
    assert minute[0].event_count == 2
    assert minute[0].duplicate_count == 1
    assert minute[0].total_tokens == 50
    assert minute[0].state == RollupState.COMPLETE
    assert reconcile_detail_to_rollup(facts, minute).status == "matched"

    repo = InMemoryUsageRollupRepository()
    first = repo.upsert(minute[0])
    second = repo.upsert(minute[0])
    changed = repo.upsert(
        build_rollup_buckets(
            [_fact("evt-1", when=base, total_tokens=31)],
            granularity=BucketGranularity.MINUTE,
            as_of=base + timedelta(minutes=2),
        )[0]
    )
    assert first.status == RollupWriteStatus.INSERTED
    assert second.status == RollupWriteStatus.DUPLICATE
    assert changed.status == RollupWriteStatus.SUPERSEDED


def test_partial_stale_and_sealed_buckets_do_not_backfill_missing_as_zero() -> None:
    base = datetime(2026, 7, 12, 10, 1, 30, tzinfo=UTC)
    initial = build_rollup_buckets([_fact("evt-1", when=base)], granularity=BucketGranularity.MINUTE)
    denominator_by_bucket = {initial[0].key.identity: 2}

    partial = build_rollup_buckets(
        [_fact("evt-1", when=base)],
        granularity=BucketGranularity.MINUTE,
        as_of=base + timedelta(minutes=2),
        denominator_by_bucket=denominator_by_bucket,
    )[0]
    stale = build_rollup_buckets(
        [_fact("evt-1", when=base)],
        granularity=BucketGranularity.MINUTE,
        as_of=base + timedelta(hours=2),
    )[0]
    sealed = build_rollup_buckets(
        [_fact("evt-1", when=base)],
        granularity=BucketGranularity.MINUTE,
        as_of=base + timedelta(minutes=2),
        sealed_before=base + timedelta(minutes=1),
    )[0]

    assert partial.state == RollupState.PARTIAL
    assert partial.coverage == 0.5
    assert partial.total_tokens == 30
    assert partial.partial_reason == "source_coverage_partial"
    assert stale.state == RollupState.STALE
    assert sealed.state == RollupState.SEALED


def test_retention_legal_hold_unknown_policy_and_audit_hash_chain_are_safe() -> None:
    now = datetime(2026, 7, 12, tzinfo=UTC)
    held = UsageRetentionPolicy(
        data_class=UsageDataClass.RAW_USAGE_FACT,
        retention_days=30,
        residency="cn",
        classification="internal",
        legal_hold=True,
    )
    unknown = UsageRetentionPolicy(
        data_class=UsageDataClass.ROLLUP,
        retention_days=30,
        residency="unknown",
        classification="internal",
    )
    audit = UsageRetentionPolicy(
        data_class=UsageDataClass.AUDIT,
        retention_days=30,
        residency="cn",
        classification="restricted",
    )

    assert evaluate_retention(held, record_time=now - timedelta(days=90), now=now).disposition == RetentionDisposition.BLOCKED_LEGAL_HOLD
    assert evaluate_retention(unknown, record_time=now - timedelta(days=90), now=now).disposition == RetentionDisposition.QUARANTINE_UNKNOWN_POLICY
    assert (
        evaluate_retention(audit, record_time=now - timedelta(days=90), now=now, requested_action=RetentionAction.DELETE).disposition
        == RetentionDisposition.BLOCKED_AUDIT_HASH_CHAIN
    )


def test_backup_restore_plan_redacts_secret_and_requires_new_target_verification() -> None:
    target = UsageBackupTarget(
        target_type=BackupTargetType.USAGE_FACT,
        logical_name="usage_fact_shadow",
        schema_version="cpv2-p20-r0",
        record_count=2,
        checksum="abc123",
        residency="cn",
    )
    manifest = create_usage_backup_manifest([target])
    plan = plan_restore(manifest, target_logical_name="usage_fact_shadow_restored")
    verified = verify_restore(
        manifest,
        restored_counts={"usage_fact_shadow": 2},
        restored_checksums={"usage_fact_shadow": "abc123"},
        schema_version="cpv2-p20-r0",
        scope_reconciled=True,
        readiness_passed=True,
    )

    assert manifest.secret_included is False
    assert manifest.content_included is False
    assert manifest.server_path_included is False
    assert plan.dry_run is True
    assert plan.restore_to_new_target is True
    assert plan.production_restore_allowed is False
    assert verified.passed is True
    with pytest.raises(ValueError, match="restore_must_target_new_isolated_destination"):
        plan_restore(manifest, target_logical_name="same-target", restore_to_new_target=False)


def test_price_catalog_cost_headroom_and_cutover_remain_non_authoritative() -> None:
    base = datetime(2026, 7, 12, 10, 1, 30, tzinfo=UTC)
    bucket = build_rollup_buckets(
        [_fact("evt-1", when=base, input_tokens=1500, output_tokens=500, total_tokens=2000)],
        granularity=BucketGranularity.MINUTE,
        as_of=base + timedelta(minutes=1),
    )[0]
    price = PriceCatalogEntry(
        price_catalog_ref="price:gpt-test:v1",
        model="gpt-test",
        currency="USD",
        exchange_rate_date=date(2026, 7, 12),
        input_minor_per_1k=Decimal("2.0"),
        output_minor_per_1k=Decimal("6.0"),
        owner="Data/Finance",
    )

    cost = project_rollup_cost(bucket, price)
    benchmark = synthetic_headroom_benchmark(
        sample_size=1000,
        qps=100,
        p95_ms=50,
        p99_ms=90,
        storage_bytes=4096,
        unit_cost_minor=3,
    )
    cutover = prepare_cutover_request(dual_read_compare_passed=True)

    assert cost.total_minor_units == 6
    assert benchmark.two_x_headroom_claimed_for_production is False
    assert benchmark.status == "non_production_envelope"
    assert USAGE_AUTHORITY_SWITCH_ALLOWED is False
    assert cutover.authority_switch_allowed is False
    assert cutover.production_restore_allowed is False
    assert cutover.old_usage_ledger_remains_authoritative is True
