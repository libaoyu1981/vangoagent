from __future__ import annotations

from datetime import UTC, datetime

from app.observability.telemetry_consumer import ConsumerMessage, MessageOutcome, ReplayBudget, TelemetryConsumerProof
from app.observability.telemetry_envelope import TelemetryEnvelope
from app.observability.telemetry_schema import ExecutionContextType, SCHEMA_VERSION, SpanKind
from app.observability.usage_fact import (
    DEFAULT_PRICE_VERSION,
    QuarantineReason,
    QuarantineRecord,
    SourceIdentity,
    usage_fact_from_envelope,
)
from app.observability.usage_fact_repo import InMemoryCheckpointStore, InMemoryUsageFactRepository, IngestStatus
from app.observability.usage_reconciliation import reconcile_usage_by_scope_day_model


def _envelope(**overrides: object) -> TelemetryEnvelope:
    values = {
        "tenant_id": "tenant-1",
        "project_id": "project-1",
        "environment_id": "env-1",
        "agent_id": "agent-1",
        "revision_id": "rev-1",
        "endpoint_id": "endpoint-1",
        "deployment_id": "deployment-1",
        "run_id": "run-1",
        "trace_id": "trace-1",
        "span_id": "span-1",
        "execution_context_type": ExecutionContextType.ENDPOINT_REQUEST,
        "span_kind": SpanKind.MODEL,
        "timestamp": datetime(2026, 7, 12, 10, 0, tzinfo=UTC),
        "attributes": {
            "gen_ai.request.model": "gpt-test",
            "gen_ai.usage.input_tokens": 7,
            "gen_ai.usage.output_tokens": 5,
        },
        "metric_labels": {
            "span_kind": "model",
            "execution_context_type": "endpoint_request",
            "coverage_state": "captured",
        },
        "schema_version": SCHEMA_VERSION,
    }
    values.update(overrides)
    return TelemetryEnvelope(**values)


def _message(source_event_id: str, **envelope_overrides: object) -> ConsumerMessage:
    return ConsumerMessage(
        source_system="p18-runtime-emitter",
        source_event_id=source_event_id,
        partition="tenant-1/project-1",
        offset=int(source_event_id.rsplit("-", 1)[-1]) if "-" in source_event_id else 1,
        envelope=_envelope(**envelope_overrides),
    )


def test_consumer_idempotent_duplicate_and_out_of_order_replay() -> None:
    consumer = TelemetryConsumerProof()
    messages = [_message("event-2", span_id="span-2"), _message("event-1", span_id="span-1"), _message("event-1", span_id="span-1")]

    results = consumer.consume_batch(messages, owner="worker-a", replay_budget=ReplayBudget(max_messages=10))

    assert [result.outcome for result in results] == [
        MessageOutcome.INGESTED,
        MessageOutcome.INGESTED,
        MessageOutcome.DUPLICATE,
    ]
    assert consumer.repository.active_fact_count == 2
    assert consumer.metrics()["usage_authority_switch_allowed"] is False
    assert consumer.checkpoints.get("tenant-1/project-1") is not None


def test_out_of_order_batch_checkpoints_max_offset_not_last_message() -> None:
    consumer = TelemetryConsumerProof()
    messages = [_message("event-5", span_id="span-5"), _message("event-2", span_id="span-2")]

    consumer.consume_batch(messages, owner="worker-a", replay_budget=ReplayBudget(max_messages=10))

    checkpoint = consumer.checkpoints.get("tenant-1/project-1")
    assert checkpoint is not None
    assert checkpoint.offset == 5
    assert checkpoint.watermark == "5"


def test_malformed_usage_tokens_are_quarantined_not_zero_filled() -> None:
    record = usage_fact_from_envelope(
        _envelope(
            attributes={
                "gen_ai.request.model": "gpt-test",
                "gen_ai.usage.input_tokens": "not-a-number",
                "gen_ai.usage.output_tokens": 5,
            }
        ),
        source_system="runtime",
        source_event_id="malformed-usage",
    )

    assert isinstance(record, QuarantineRecord)
    assert record.reason == QuarantineReason.MALFORMED_USAGE
    assert "gen_ai.usage.input_tokens" in record.detail


def test_absent_usage_tokens_still_default_without_quarantine() -> None:
    fact = usage_fact_from_envelope(
        _envelope(attributes={"gen_ai.request.model": "gpt-test"}),
        source_system="runtime",
        source_event_id="absent-usage",
    )

    assert not isinstance(fact, QuarantineRecord)
    assert fact.input_tokens == 0
    assert fact.output_tokens == 0
    assert fact.total_tokens == 0


def test_same_source_event_across_transform_version_supersedes_projection_not_fact_count() -> None:
    repo = InMemoryUsageFactRepository()
    first = usage_fact_from_envelope(
        _envelope(),
        source_system="runtime",
        source_event_id="same-event",
        transform_version="transform-v1",
        price_version="price-v1",
    )
    second = usage_fact_from_envelope(
        _envelope(),
        source_system="runtime",
        source_event_id="same-event",
        transform_version="transform-v2",
        price_version="price-v2",
    )

    assert repo.ingest(first).status == IngestStatus.INSERTED  # type: ignore[arg-type]
    result = repo.ingest(second)  # type: ignore[arg-type]

    assert result.status == IngestStatus.SUPERSEDED
    assert repo.active_fact_count == 1
    assert len(repo.history()) == 2


def test_source_identity_collision_quarantines_cross_scope_sentinel() -> None:
    repo = InMemoryUsageFactRepository()
    first = usage_fact_from_envelope(_envelope(tenant_id="tenant-a"), source_system="runtime", source_event_id="same-id")
    second = usage_fact_from_envelope(_envelope(tenant_id="tenant-b"), source_system="runtime", source_event_id="same-id")

    assert repo.ingest(first).status == IngestStatus.INSERTED  # type: ignore[arg-type]
    result = repo.ingest(second)  # type: ignore[arg-type]

    assert result.status == IngestStatus.COLLISION
    assert repo.active_fact_count == 1
    assert repo.quarantine_records()[-1].reason == QuarantineReason.SOURCE_IDENTITY_COLLISION


def test_unknown_schema_and_null_scope_quarantine_without_defaulting() -> None:
    unknown_schema = usage_fact_from_envelope(
        _envelope(schema_version="future-schema"),
        source_system="runtime",
        source_event_id="unknown-schema",
    )
    null_scope = usage_fact_from_envelope(
        _envelope(environment_id=None),
        source_system="runtime",
        source_event_id="null-scope",
    )

    assert unknown_schema.reason == QuarantineReason.UNKNOWN_SCHEMA  # type: ignore[union-attr]
    assert null_scope.reason == QuarantineReason.INVALID_SCOPE  # type: ignore[union-attr]
    assert null_scope.scope_hint["environment_id"] is None  # type: ignore[union-attr]


def test_sensitive_attributes_are_quarantined_before_fact_creation() -> None:
    record = usage_fact_from_envelope(
        _envelope(attributes={"prompt": "raw prompt", "gen_ai.usage.input_tokens": 1}),
        source_system="runtime",
        source_event_id="sensitive",
    )

    assert record.reason == QuarantineReason.INVALID_ENVELOPE  # type: ignore[union-attr]
    assert "forbidden_attribute_key:prompt" in record.detail  # type: ignore[union-attr]


def test_poison_message_goes_to_dlq_and_does_not_block_partition() -> None:
    consumer = TelemetryConsumerProof()
    messages = [
        ConsumerMessage("runtime", "poison-1", "tenant-1/project-1", 1, poison=True),
        _message("event-2", span_id="span-2"),
    ]

    results = consumer.consume_batch(messages, owner="worker-a", replay_budget=ReplayBudget(max_messages=10))

    assert results[0].outcome == MessageOutcome.DLQ
    assert results[1].outcome == MessageOutcome.INGESTED
    assert consumer.repository.active_fact_count == 1
    assert len(consumer.dlq) == 1


def test_replay_budget_bounds_batch_and_prevents_unbounded_replay() -> None:
    consumer = TelemetryConsumerProof()
    results = consumer.consume_batch(
        [_message("event-1"), _message("event-2", span_id="span-2")],
        owner="worker-a",
        replay_budget=ReplayBudget(max_messages=1),
    )

    assert {result.outcome for result in results} == {MessageOutcome.DLQ}
    assert consumer.repository.active_fact_count == 0


def test_checkpoint_fencing_rejects_stale_commit() -> None:
    store = InMemoryCheckpointStore()
    first = store.acquire_lease("partition-a", "worker-a")
    second = store.acquire_lease("partition-a", "worker-b")

    try:
        store.commit(first, watermark="1", offset=1)
    except RuntimeError as exc:
        assert str(exc) == "lease_fencing_conflict"
    else:  # pragma: no cover - explicit failure path
        raise AssertionError("stale checkpoint commit unexpectedly succeeded")
    assert store.commit(second, watermark="2", offset=2).offset == 2


def test_dual_read_reconciliation_uses_scope_day_model_price_not_global_count() -> None:
    fact = usage_fact_from_envelope(_envelope(), source_system="runtime", source_event_id="event-1")
    rows = reconcile_usage_by_scope_day_model(
        [
            {
                "tenant_id": "tenant-1",
                "project": "project-1",
                "created_at": "2026-07-12T10:00:00+00:00",
                "model": "gpt-test",
                "price_version": "legacy",
                "total_tokens": 12,
                "cost_usd": 0,
            }
        ],
        [fact],  # type: ignore[list-item]
    )

    keys = {row.key for row in rows}
    assert ("tenant-1", "project-1", "2026-07-12", "gpt-test", "legacy") in keys
    assert ("tenant-1", "project-1", "2026-07-12", "gpt-test", DEFAULT_PRICE_VERSION) in keys
    assert sum(row.old_count for row in rows) == 1
    assert sum(row.new_count for row in rows) == 1


def test_source_identity_requires_source_system_and_event_id() -> None:
    assert SourceIdentity("", "event").validate() == ["missing_source_system"]
    assert SourceIdentity("runtime", "").validate() == ["missing_source_event_id"]
