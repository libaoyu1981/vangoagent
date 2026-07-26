"""P22 saved-view and safe deep-link proof repository."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from app.gateway.resource_scope import ResourceScope, VersionSelector
from app.observability.trace_query import QueryWindow, safe_cache_key, safe_deep_link_params


@dataclass(frozen=True)
class SavedTraceView:
    saved_view_id: str
    owner_subject_id: str
    resource_scope: ResourceScope
    params: Mapping[str, Any]
    contract_version: str = "cpv2-p22-r0-trace-query-v1"

    def public(self) -> dict[str, Any]:
        return {
            "saved_view_id": self.saved_view_id,
            "owner_subject_id": self.owner_subject_id,
            "resource_scope": self.resource_scope.normalized(),
            "params": safe_deep_link_params(self.params),
            "contract_version": self.contract_version,
        }


@dataclass
class InMemoryTraceSavedViewRepository:
    _views: dict[str, SavedTraceView] = field(default_factory=dict)

    def save(self, view: SavedTraceView) -> SavedTraceView:
        safe_deep_link_params(view.params)
        self._views[view.saved_view_id] = view
        return view

    def get(self, saved_view_id: str, *, subject_id: str, scope: ResourceScope) -> SavedTraceView | None:
        view = self._views.get(saved_view_id)
        if not view or view.owner_subject_id != subject_id:
            return None
        view.resource_scope.assert_same_authority(scope)
        return view

    def cache_key(
        self,
        *,
        subject_id: str,
        capability_version: str,
        scope: ResourceScope,
        selector: VersionSelector,
        window: QueryWindow,
        saved_view_id: str | None,
    ) -> str:
        return safe_cache_key(
            subject_id=subject_id,
            capability_version=capability_version,
            scope=scope,
            selector=selector,
            window=window,
            saved_view_id=saved_view_id,
        )
