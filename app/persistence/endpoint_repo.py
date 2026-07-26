"""P25 in-memory Stable Endpoint repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.gateway.resource_scope import ResourceScope
from app.release.endpoint import StableEndpoint


@dataclass
class InMemoryEndpointRepository:
    endpoints: dict[tuple[str, str], StableEndpoint] = field(default_factory=dict)

    def put(self, endpoint: StableEndpoint) -> None:
        self.endpoints[(endpoint.endpoint_id, endpoint.endpoint_version)] = endpoint

    def get(self, endpoint_id: str, endpoint_version: str, *, scope: ResourceScope) -> StableEndpoint:
        endpoint = self.endpoints[(endpoint_id, endpoint_version)]
        scope.assert_same_authority(endpoint.scope)
        return endpoint
