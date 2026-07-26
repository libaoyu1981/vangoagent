"""P25 in-memory Revision repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.gateway.resource_scope import ResourceScope
from app.release.revision import ImmutableRevision


@dataclass
class InMemoryRevisionRepository:
    revisions: dict[tuple[str, str], ImmutableRevision] = field(default_factory=dict)

    def put(self, revision: ImmutableRevision) -> None:
        self.revisions[(revision.revision_id, revision.revision_version)] = revision

    def get(self, revision_id: str, revision_version: str, *, scope: ResourceScope) -> ImmutableRevision:
        revision = self.revisions[(revision_id, revision_version)]
        scope.assert_same_authority(revision.scope)
        return revision
