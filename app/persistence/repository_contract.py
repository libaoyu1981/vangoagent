"""P11 repository list contract adapters.

The in-memory adapter is a proof/contract test harness for SQLite, PostgreSQL
and dual-read semantics.  It is not wired into production routes and does not
switch any existing repository primary.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cmp_to_key
from typing import Any, Iterable, Mapping, Protocol

from app.gateway.resource_scope import ResourceScope
from app.persistence.capabilities import (
    RepositoryBackend,
    RepositoryCapability,
    RepositoryCapabilityManifest,
    cursor_manifest,
)
from app.persistence.cursor import CursorBinding, CursorCodec
from app.persistence.list_contract import FixedWindowEnvelope, ListEnvelope, ListRequest


class RepositoryListContract(Protocol):
    manifest: RepositoryCapabilityManifest

    def list_page(self, request: ListRequest) -> ListEnvelope:
        ...


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _field_value(item: Mapping[str, Any], field: str) -> str:
    return str(item.get(field) or "")


def _compare_values(left: str, right: str, *, descending: bool) -> int:
    if left == right:
        return 0
    if descending:
        return -1 if left > right else 1
    return -1 if left < right else 1


def _compare_items(left: Mapping[str, Any], right: Mapping[str, Any], sort: tuple[str, ...]) -> int:
    for spec in sort:
        descending = spec.startswith("-")
        field = spec[1:] if descending else spec
        result = _compare_values(_field_value(left, field), _field_value(right, field), descending=descending)
        if result:
            return result
    return 0


def _position(item: Mapping[str, Any], sort: tuple[str, ...]) -> str:
    payload = []
    for spec in sort:
        field = spec[1:] if spec.startswith("-") else spec
        payload.append([field, _field_value(item, field)])
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _position_to_item(position: str) -> dict[str, str]:
    try:
        pairs = json.loads(position)
    except json.JSONDecodeError:
        return {}
    return {str(key): str(value) for key, value in pairs}


def _is_after_position(item: Mapping[str, Any], cursor_position: str, sort: tuple[str, ...]) -> bool:
    cursor_item = _position_to_item(cursor_position)
    if not cursor_item:
        return False
    return _compare_items(item, cursor_item, sort) > 0


def _item_scope_value(item: Mapping[str, Any], name: str) -> str | None:
    aliases = {
        "tenant_id": ("tenant_id", "tenant"),
        "project_id": ("project_id", "project"),
        "agent_id": ("agent_id", "agent"),
        "environment_id": ("environment_id", "environment"),
        "resource_type": ("resource_type",),
        "resource_id": ("resource_id", "id", "run_id", "approval_id", "event_id"),
    }
    for key in aliases[name]:
        value = item.get(key)
        if value is not None and value != "":
            return str(value)
    return None


def _matches_scope(item: Mapping[str, Any], scope: ResourceScope) -> bool:
    for name, expected in scope.normalized().items():
        if name == "scope_level" or not expected:
            continue
        actual = _item_scope_value(item, name)
        if actual is not None and actual != str(expected):
            return False
    return True


def _matches_filters(item: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    for key, expected in filters.items():
        if str(item.get(key) or "") != str(expected):
            return False
    return True


def _snapshot_filter(items: Iterable[Mapping[str, Any]], as_of: str) -> list[Mapping[str, Any]]:
    return [item for item in items if not item.get("created_at") or str(item.get("created_at")) <= as_of]


@dataclass(slots=True)
class InMemoryCursorRepository:
    backend: RepositoryBackend | str
    items: tuple[Mapping[str, Any], ...]
    cursor_codec: CursorCodec
    backend_id: str
    manifest: RepositoryCapabilityManifest
    available_capabilities: tuple[RepositoryCapability, ...]

    @classmethod
    def build(
        cls,
        *,
        backend: RepositoryBackend | str,
        items: Iterable[Mapping[str, Any]],
        cursor_codec: CursorCodec,
        backend_id: str | None = None,
        read_source: str = "primary",
        degraded: bool = False,
        lag_ms: int | None = None,
        diff_count: int | None = None,
    ) -> "InMemoryCursorRepository":
        backend_value = RepositoryBackend(backend)
        manifest = cursor_manifest(
            backend_id=backend_id or f"{backend_value.value}-contract",
            backend=backend_value,
            read_source=read_source,
            degraded=degraded,
            lag_ms=lag_ms,
            diff_count=diff_count,
        )
        available = (
            RepositoryCapability.CURSOR_LIST,
            RepositoryCapability.STABLE_ORDER,
            RepositoryCapability.SCOPE_PREDICATE,
            RepositoryCapability.TIE_BREAKER,
            RepositoryCapability.SNAPSHOT_AS_OF,
            RepositoryCapability.BULK_READ,
        )
        return cls(
            backend=backend_value,
            items=tuple(dict(item) for item in items),
            cursor_codec=cursor_codec,
            backend_id=manifest.backend_id,
            manifest=manifest,
            available_capabilities=available,
        )

    def list_page(self, request: ListRequest) -> ListEnvelope:
        self.manifest.assert_startup_ready(self.available_capabilities)
        as_of = request.as_of or _now_iso()
        cursor_binding: CursorBinding | None = None
        if request.cursor:
            cursor_binding = self.cursor_codec.decode_and_validate(
                request.cursor,
                expected_subject_id=request.subject_id,
                expected_credential_or_capability_version=request.credential_or_capability_version,
                expected_resource_scope=request.resource_scope,
                expected_effective_filter_digest=request.filter_digest,
                expected_sort=request.sort,
            )
            as_of = cursor_binding.as_of

        scoped = [item for item in self.items if _matches_scope(item, request.resource_scope)]
        filtered = [item for item in scoped if _matches_filters(item, request.normalized_filters)]
        snapshotted = _snapshot_filter(filtered, as_of)
        ordered = sorted(snapshotted, key=cmp_to_key(lambda a, b: _compare_items(a, b, request.sort)))
        if cursor_binding:
            ordered = [item for item in ordered if _is_after_position(item, cursor_binding.tie_breaker, request.sort)]

        page = ordered[: request.limit + 1]
        has_more = len(page) > request.limit
        visible = tuple(dict(item) for item in page[: request.limit])
        next_cursor = None
        if has_more and visible:
            binding = self.cursor_codec.new_binding(
                subject_id=request.subject_id,
                credential_or_capability_version=request.credential_or_capability_version,
                resource_scope=request.resource_scope,
                effective_filter_digest=request.filter_digest,
                sort=request.sort,
                as_of=as_of,
                tie_breaker=_position(visible[-1], request.sort),
            )
            next_cursor = self.cursor_codec.encode(binding)
        return ListEnvelope(
            items=visible,
            next_cursor=next_cursor,
            has_more=has_more,
            as_of=as_of,
            resource_scope=request.resource_scope,
            sort=request.sort,
            effective_filters=request.normalized_filters,
            request_id=request.request_id,
            contract_version=request.contract_version,
            backend_id=self.backend_id,
        )


@dataclass(slots=True)
class FixedWindowListAdapter:
    items: tuple[Mapping[str, Any], ...]
    backend_id: str = "fixed-window-v1"
    window_order: str = "seq_asc"

    def list_window(self, request: ListRequest) -> FixedWindowEnvelope:
        scoped = [item for item in self.items if _matches_scope(item, request.resource_scope)]
        filtered = [item for item in scoped if _matches_filters(item, request.normalized_filters)]
        ordered = sorted(filtered, key=cmp_to_key(lambda a, b: _compare_items(a, b, request.sort)))
        visible = tuple(dict(item) for item in ordered[: request.limit])
        return FixedWindowEnvelope(
            items=visible,
            window_limit=request.limit,
            window_order=self.window_order,
            truncated=len(ordered) > len(visible),
            resource_scope=request.resource_scope,
            request_id=request.request_id,
            backend_id=self.backend_id,
        )
