from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from .usage_fact import QuarantineReason, QuarantineRecord, SourceIdentity, UsageFact


class IngestStatus(StrEnum):
    INSERTED = "inserted"
    DUPLICATE = "duplicate"
    SUPERSEDED = "superseded"
    COLLISION = "collision"
    QUARANTINED = "quarantined"


@dataclass(frozen=True)
class IngestResult:
    status: IngestStatus
    fact: UsageFact | None = None
    quarantine: QuarantineRecord | None = None
    active_fact_count: int = 0


@dataclass
class InMemoryUsageFactRepository:
    _facts: dict[tuple[str, str], UsageFact] = field(default_factory=dict)
    _quarantine: list[QuarantineRecord] = field(default_factory=list)
    _history: list[UsageFact] = field(default_factory=list)

    def ingest(self, item: UsageFact | QuarantineRecord) -> IngestResult:
        if isinstance(item, QuarantineRecord):
            self._quarantine.append(item)
            return IngestResult(IngestStatus.QUARANTINED, quarantine=item, active_fact_count=self.active_fact_count)
        if validation_errors := item.validate():
            record = QuarantineRecord(
                source_identity=item.source_identity,
                reason=QuarantineReason.INVALID_SCOPE,
                detail=";".join(validation_errors),
                scope_hint={
                    "tenant_id": item.tenant_id,
                    "project_id": item.project_id,
                    "environment_id": item.environment_id,
                    "agent_id": item.agent_id,
                    "revision_id": item.revision_id,
                    "endpoint_id": item.endpoint_id,
                },
            )
            self._quarantine.append(record)
            return IngestResult(IngestStatus.QUARANTINED, quarantine=record, active_fact_count=self.active_fact_count)
        key = item.source_identity.key
        existing = self._facts.get(key)
        if existing is None:
            self._facts[key] = item
            self._history.append(item)
            return IngestResult(IngestStatus.INSERTED, fact=item, active_fact_count=self.active_fact_count)
        if existing.raw_fact_hash != item.raw_fact_hash:
            record = QuarantineRecord(
                source_identity=item.source_identity,
                reason=QuarantineReason.SOURCE_IDENTITY_COLLISION,
                detail=f"existing={existing.raw_fact_hash};incoming={item.raw_fact_hash}",
                scope_hint={
                    "tenant_id": item.tenant_id,
                    "project_id": item.project_id,
                    "environment_id": item.environment_id,
                },
            )
            self._quarantine.append(record)
            return IngestResult(IngestStatus.COLLISION, quarantine=record, active_fact_count=self.active_fact_count)
        if existing.projection_hash == item.projection_hash:
            return IngestResult(IngestStatus.DUPLICATE, fact=existing, active_fact_count=self.active_fact_count)
        self._facts[key] = item
        self._history.append(item)
        return IngestResult(IngestStatus.SUPERSEDED, fact=item, active_fact_count=self.active_fact_count)

    @property
    def active_fact_count(self) -> int:
        return len(self._facts)

    @property
    def quarantine_count(self) -> int:
        return len(self._quarantine)

    def active_facts(self) -> tuple[UsageFact, ...]:
        return tuple(self._facts.values())

    def quarantine_records(self) -> tuple[QuarantineRecord, ...]:
        return tuple(self._quarantine)

    def history(self) -> tuple[UsageFact, ...]:
        return tuple(self._history)


@dataclass(frozen=True)
class Checkpoint:
    partition: str
    watermark: str
    offset: int
    fencing_token: int
    lease_owner: str
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class InMemoryCheckpointStore:
    _checkpoints: dict[str, Checkpoint] = field(default_factory=dict)
    _fencing: dict[str, int] = field(default_factory=dict)

    def acquire_lease(self, partition: str, owner: str) -> Checkpoint:
        token = self._fencing.get(partition, 0) + 1
        self._fencing[partition] = token
        current = self._checkpoints.get(partition)
        checkpoint = Checkpoint(
            partition=partition,
            watermark=current.watermark if current else "",
            offset=current.offset if current else 0,
            fencing_token=token,
            lease_owner=owner,
        )
        self._checkpoints[partition] = checkpoint
        return checkpoint

    def commit(self, checkpoint: Checkpoint, *, watermark: str, offset: int) -> Checkpoint:
        current_token = self._fencing.get(checkpoint.partition)
        if current_token != checkpoint.fencing_token:
            raise RuntimeError("lease_fencing_conflict")
        updated = Checkpoint(
            partition=checkpoint.partition,
            watermark=watermark,
            offset=offset,
            fencing_token=checkpoint.fencing_token,
            lease_owner=checkpoint.lease_owner,
        )
        self._checkpoints[checkpoint.partition] = updated
        return updated

    def get(self, partition: str) -> Checkpoint | None:
        return self._checkpoints.get(partition)
