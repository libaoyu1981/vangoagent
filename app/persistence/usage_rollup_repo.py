from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from app.observability.usage_rollup import RollupBucketKey, UsageRollupBucket


class RollupWriteStatus(StrEnum):
    INSERTED = "inserted"
    DUPLICATE = "duplicate"
    SUPERSEDED = "superseded"


@dataclass(frozen=True)
class RollupWriteResult:
    status: RollupWriteStatus
    bucket_key: RollupBucketKey
    active_projection_hash: str


@dataclass
class InMemoryUsageRollupRepository:
    """P20-R0 repository contract proof for deterministic rollup writes."""

    _active: dict[tuple[object, ...], UsageRollupBucket] = field(default_factory=dict)
    _history: dict[tuple[object, ...], list[UsageRollupBucket]] = field(default_factory=dict)

    def upsert(self, bucket: UsageRollupBucket) -> RollupWriteResult:
        identity = bucket.key.identity
        current = self._active.get(identity)
        if current is None:
            self._active[identity] = bucket
            self._history.setdefault(identity, []).append(bucket)
            return RollupWriteResult(RollupWriteStatus.INSERTED, bucket.key, bucket.projection_hash)
        if current.projection_hash == bucket.projection_hash:
            return RollupWriteResult(RollupWriteStatus.DUPLICATE, bucket.key, current.projection_hash)
        self._active[identity] = bucket
        self._history.setdefault(identity, []).append(bucket)
        return RollupWriteResult(RollupWriteStatus.SUPERSEDED, bucket.key, bucket.projection_hash)

    def active_buckets(self) -> list[UsageRollupBucket]:
        return list(self._active.values())

    def history_for(self, key: RollupBucketKey) -> list[UsageRollupBucket]:
        return list(self._history.get(key.identity, []))
