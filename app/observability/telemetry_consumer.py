from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Iterable

from .telemetry_envelope import TelemetryEnvelope
from .usage_fact import QuarantineReason, QuarantineRecord, SourceIdentity, usage_fact_from_envelope
from .usage_fact_repo import Checkpoint, InMemoryCheckpointStore, InMemoryUsageFactRepository, IngestResult, IngestStatus

CONSUMER_RUNTIME_PRODUCTION_ENABLED = False
USAGEFACT_AUTHORITY_SWITCH_ALLOWED = False


class MessageOutcome(StrEnum):
    INGESTED = "ingested"
    DUPLICATE = "duplicate"
    SUPERSEDED = "superseded"
    QUARANTINED = "quarantined"
    DLQ = "dlq"


@dataclass(frozen=True)
class ReplayBudget:
    max_messages: int
    max_partitions: int = 1

    def validate(self, message_count: int, partition_count: int) -> list[str]:
        errors: list[str] = []
        if self.max_messages < 1:
            errors.append("replay_budget_must_be_positive")
        if message_count > self.max_messages:
            errors.append("replay_budget_exceeded")
        if partition_count > self.max_partitions:
            errors.append("partition_budget_exceeded")
        return errors


@dataclass(frozen=True)
class ConsumerMessage:
    source_system: str
    source_event_id: str
    partition: str
    offset: int
    envelope: TelemetryEnvelope | None = None
    poison: bool = False


@dataclass(frozen=True)
class DLQRecord:
    source_identity: SourceIdentity | None
    partition: str
    offset: int
    reason: str


@dataclass(frozen=True)
class ConsumerResult:
    message: ConsumerMessage
    outcome: MessageOutcome
    ingest_result: IngestResult | None = None
    dlq_record: DLQRecord | None = None


@dataclass
class TelemetryConsumerProof:
    repository: InMemoryUsageFactRepository = field(default_factory=InMemoryUsageFactRepository)
    checkpoints: InMemoryCheckpointStore = field(default_factory=InMemoryCheckpointStore)
    dlq: list[DLQRecord] = field(default_factory=list)

    def consume_batch(
        self,
        messages: Iterable[ConsumerMessage],
        *,
        owner: str,
        replay_budget: ReplayBudget,
    ) -> list[ConsumerResult]:
        batch = list(messages)
        partitions = {message.partition for message in batch}
        if errors := replay_budget.validate(len(batch), len(partitions)):
            record = DLQRecord(None, "*", -1, ";".join(errors))
            self.dlq.append(record)
            return [ConsumerResult(message, MessageOutcome.DLQ, dlq_record=record) for message in batch]
        leases = {partition: self.checkpoints.acquire_lease(partition, owner) for partition in partitions}
        results: list[ConsumerResult] = []
        latest: dict[str, ConsumerMessage] = {}
        for message in batch:
            result = self._consume_one(message)
            results.append(result)
            # Checkpoint watermark must be the max offset in the batch, not the
            # last message seen: an out-of-order batch must never move the
            # watermark backwards.
            current = latest.get(message.partition)
            if current is None or message.offset > current.offset:
                latest[message.partition] = message
        for partition, message in latest.items():
            lease = leases[partition]
            self.checkpoints.commit(lease, watermark=str(message.offset), offset=message.offset)
        return results

    def _consume_one(self, message: ConsumerMessage) -> ConsumerResult:
        if message.poison or message.envelope is None:
            identity = SourceIdentity(message.source_system, message.source_event_id) if message.source_event_id else None
            record = DLQRecord(identity, message.partition, message.offset, "poison_message")
            self.dlq.append(record)
            if identity is not None:
                self.repository.ingest(
                    QuarantineRecord(identity, QuarantineReason.POISON_MESSAGE, "poison_message", {"partition": message.partition})
                )
            return ConsumerResult(message, MessageOutcome.DLQ, dlq_record=record)
        item = usage_fact_from_envelope(
            message.envelope,
            source_system=message.source_system,
            source_event_id=message.source_event_id,
        )
        ingest_result = self.repository.ingest(item)
        outcome = {
            IngestStatus.INSERTED: MessageOutcome.INGESTED,
            IngestStatus.DUPLICATE: MessageOutcome.DUPLICATE,
            IngestStatus.SUPERSEDED: MessageOutcome.SUPERSEDED,
            IngestStatus.COLLISION: MessageOutcome.QUARANTINED,
            IngestStatus.QUARANTINED: MessageOutcome.QUARANTINED,
        }[ingest_result.status]
        return ConsumerResult(message, outcome, ingest_result=ingest_result)

    def metrics(self) -> dict[str, int | bool]:
        return {
            "active_fact_count": self.repository.active_fact_count,
            "quarantine_count": self.repository.quarantine_count,
            "dlq_count": len(self.dlq),
            "production_runtime_enabled": CONSUMER_RUNTIME_PRODUCTION_ENABLED,
            "usage_authority_switch_allowed": USAGEFACT_AUTHORITY_SWITCH_ALLOWED,
        }
