from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from app.observability.overview_read_model import OverviewResponse


class CacheLookupStatus(StrEnum):
    MISS = "miss"
    HIT = "hit"
    NOT_MODIFIED = "not_modified"
    STAMPEDE_SUPPRESSED = "stampede_suppressed"


@dataclass(frozen=True)
class OverviewCacheKey:
    subject_id: str
    capability_version: str
    resource_scope: tuple[Any, ...]
    selector: tuple[tuple[str, Any], ...]
    requested_window: tuple[str, str, str]
    contract_version: str

    @property
    def stable_key(self) -> str:
        payload = {
            "subject_id": self.subject_id,
            "capability_version": self.capability_version,
            "resource_scope": self.resource_scope,
            "selector": self.selector,
            "requested_window": self.requested_window,
            "contract_version": self.contract_version,
        }
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CacheLookup:
    status: CacheLookupStatus
    key: OverviewCacheKey
    etag: str | None = None
    response: OverviewResponse | None = None


@dataclass
class InMemoryOverviewReadModelCache:
    """P21-R0 local proof cache with ETag and simple stampede suppression."""

    _items: dict[str, OverviewResponse] = field(default_factory=dict)
    _inflight: set[str] = field(default_factory=set)

    def make_key(
        self,
        *,
        subject_id: str,
        capability_version: str,
        response: OverviewResponse,
    ) -> OverviewCacheKey:
        return OverviewCacheKey(
            subject_id=subject_id,
            capability_version=capability_version,
            resource_scope=response.resource_scope.key,
            selector=tuple(sorted(response.selector.items())),
            requested_window=response.requested_window.key,
            contract_version=response.contract_version,
        )

    def get(self, key: OverviewCacheKey, *, if_none_match: str | None = None) -> CacheLookup:
        response = self._items.get(key.stable_key)
        if response is None:
            return CacheLookup(CacheLookupStatus.MISS, key)
        if if_none_match and if_none_match == response.etag:
            return CacheLookup(CacheLookupStatus.NOT_MODIFIED, key, response.etag)
        return CacheLookup(CacheLookupStatus.HIT, key, response.etag, response)

    def set(self, key: OverviewCacheKey, response: OverviewResponse) -> CacheLookup:
        self._items[key.stable_key] = response
        self._inflight.discard(key.stable_key)
        return CacheLookup(CacheLookupStatus.HIT, key, response.etag, response)

    def begin_compute(self, key: OverviewCacheKey) -> CacheLookupStatus:
        if key.stable_key in self._inflight:
            return CacheLookupStatus.STAMPEDE_SUPPRESSED
        self._inflight.add(key.stable_key)
        return CacheLookupStatus.MISS

    def cancel_compute(self, key: OverviewCacheKey) -> None:
        self._inflight.discard(key.stable_key)
