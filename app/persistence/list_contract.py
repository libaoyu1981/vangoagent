"""P11 language-neutral list request/envelope contracts."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Mapping

from app.gateway.resource_scope import ResourceScope, ScopeContractError
from app.persistence.capabilities import P11_REPOSITORY_CONTRACT_VERSION


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def normalize_effective_filters(filters: Mapping[str, Any] | None) -> dict[str, Any]:
    return {str(key): filters[key] for key in sorted(filters or {})}


def effective_filter_digest(filters: Mapping[str, Any] | None) -> str:
    return hashlib.sha256(_canonical_json(normalize_effective_filters(filters)).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class ListRequest:
    subject_id: str
    credential_or_capability_version: str
    resource_scope: ResourceScope
    effective_filters: Mapping[str, Any]
    sort: tuple[str, ...] = ("-created_at", "id")
    limit: int = 50
    cursor: str | None = None
    request_id: str | None = None
    as_of: str | None = None
    contract_version: str = P11_REPOSITORY_CONTRACT_VERSION

    def __post_init__(self) -> None:
        if not self.subject_id:
            raise ScopeContractError("SUBJECT_REQUIRED", "subject_id is required")
        if not self.credential_or_capability_version:
            raise ScopeContractError("CAPABILITY_VERSION_REQUIRED", "capability version is required")
        if self.limit < 1 or self.limit > 500:
            raise ScopeContractError("QUERY_LIMIT_INVALID", "limit must be between 1 and 500", status_code=422)
        if not self.sort:
            raise ScopeContractError("QUERY_SORT_REQUIRED", "stable sort is required", status_code=422)

    @property
    def normalized_filters(self) -> dict[str, Any]:
        return normalize_effective_filters(self.effective_filters)

    @property
    def filter_digest(self) -> str:
        return effective_filter_digest(self.effective_filters)


@dataclass(frozen=True, slots=True)
class ListEnvelope:
    items: tuple[Mapping[str, Any], ...]
    next_cursor: str | None
    has_more: bool
    as_of: str
    resource_scope: ResourceScope
    sort: tuple[str, ...]
    effective_filters: Mapping[str, Any]
    request_id: str | None
    contract_version: str = P11_REPOSITORY_CONTRACT_VERSION
    total: int | None = None
    backend_id: str | None = None

    def public(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "items": [dict(item) for item in self.items],
            "next_cursor": self.next_cursor,
            "has_more": self.has_more,
            "as_of": self.as_of,
            "resource_scope": self.resource_scope.normalized(),
            "sort": list(self.sort),
            "effective_filters": normalize_effective_filters(self.effective_filters),
            "request_id": self.request_id,
            "contract_version": self.contract_version,
        }
        if self.total is not None:
            out["total"] = self.total
        if self.backend_id:
            out["backend_id"] = self.backend_id
        return out


@dataclass(frozen=True, slots=True)
class FixedWindowEnvelope:
    items: tuple[Mapping[str, Any], ...]
    window_limit: int
    window_order: str
    truncated: bool
    resource_scope: ResourceScope
    request_id: str | None
    contract_version: str = P11_REPOSITORY_CONTRACT_VERSION
    backend_id: str | None = None

    def public(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "items": [dict(item) for item in self.items],
            "window_limit": self.window_limit,
            "window_order": self.window_order,
            "truncated": self.truncated,
            "resource_scope": self.resource_scope.normalized(),
            "request_id": self.request_id,
            "contract_version": self.contract_version,
            "cursor_approved": False,
        }
        if self.backend_id:
            out["backend_id"] = self.backend_id
        return out
