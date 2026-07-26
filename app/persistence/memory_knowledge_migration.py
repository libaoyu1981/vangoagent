"""P14 Memory / Knowledge migration contract proof.

The target identity is a tenant/project/environment/agent namespace plus an
immutable knowledge snapshot/index binding.  Missing or mixed scope is
quarantine; empty environment never means shared writable namespace.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from app.persistence.control_object_migration import (
    ControlObjectSnapshot,
    MigrationCheckpoint,
    MigrationDisposition,
    MigrationFamily,
    MigrationMode,
    MigrationReport,
    MigrationResultItem,
    canonical_digest,
)


@dataclass(frozen=True, slots=True)
class MemoryKnowledgeMigrationRecord:
    legacy_id: str
    kind: str
    tenant_id: str | None
    project_id: str | None
    environment_id: str | None
    agent_id: str | None
    version: str
    status: str = "import_preview"
    classification: str | None = "sensitive"
    residency: str | None = "fixture"
    immutable_snapshot: bool = True

    def snapshot(self) -> ControlObjectSnapshot:
        digest = canonical_digest(
            {
                "legacy_id": self.legacy_id,
                "kind": self.kind,
                "tenant_id": self.tenant_id,
                "project_id": self.project_id,
                "environment_id": self.environment_id,
                "agent_id": self.agent_id,
                "version": self.version,
            }
        )
        return ControlObjectSnapshot(
            family=MigrationFamily.MEMORY_KNOWLEDGE,
            legacy_id=self.legacy_id,
            tenant_id=self.tenant_id,
            project_id=self.project_id,
            environment_id=self.environment_id,
            agent_id=self.agent_id,
            resource_type=self.kind,
            resource_id=self.legacy_id,
            version=self.version,
            status=self.status,
            digest=digest,
            metadata={
                "kind": self.kind,
                "namespace": "tenant/project/environment/agent namespace",
                "immutable_knowledge_snapshot_index_binding": self.immutable_snapshot,
            },
            classification=self.classification,
            residency=self.residency,
        )


def build_memory_knowledge_migration_preview(records: Iterable[MemoryKnowledgeMigrationRecord]) -> MigrationReport:
    items: list[MigrationResultItem] = []
    seen_bindings: dict[tuple[str, str, str, str, str], str] = {}
    for record in records:
        snapshot = record.snapshot()
        if not all((record.tenant_id, record.project_id, record.environment_id, record.agent_id)):
            items.append(_item(snapshot, MigrationDisposition.QUARANTINE, "missing tenant/project/environment/agent scope"))
            continue
        if record.kind == "knowledge" and not record.immutable_snapshot:
            items.append(_item(snapshot, MigrationDisposition.BLOCKED, "knowledge requires immutable knowledge snapshot/index binding"))
            continue
        binding_key = (record.tenant_id or "", record.project_id or "", record.environment_id or "", record.agent_id or "", record.legacy_id)
        previous = seen_bindings.get(binding_key)
        if previous and previous != record.version:
            items.append(_item(snapshot, MigrationDisposition.CONFLICT, "mixed version in same environment binding"))
            continue
        seen_bindings[binding_key] = record.version
        items.append(_item(snapshot, MigrationDisposition.MAPPABLE, "environment namespace binding proof", canonical_id=":".join(binding_key)))
    return MigrationReport(
        family=MigrationFamily.MEMORY_KNOWLEDGE,
        mode=MigrationMode.DRY_RUN,
        items=tuple(items),
        checkpoint=MigrationCheckpoint(
            checkpoint_id="memory-knowledge-preview",
            family=MigrationFamily.MEMORY_KNOWLEDGE,
            source_version="legacy-memory-knowledge",
            target_version="p13-environment-binding",
        ),
        write_performed=False,
        cutover_allowed=False,
    )


def _item(
    snapshot: ControlObjectSnapshot,
    disposition: MigrationDisposition,
    reason: str,
    *,
    canonical_id: str | None = None,
) -> MigrationResultItem:
    return MigrationResultItem(
        family=MigrationFamily.MEMORY_KNOWLEDGE,
        source_key=snapshot.legacy_id,
        disposition=disposition,
        reason=reason,
        canonical_id=canonical_id,
        tenant_id=snapshot.tenant_id,
        project_id=snapshot.project_id,
        environment_id=snapshot.environment_id,
        resource_id=snapshot.resource_id,
        version=snapshot.version,
        status=snapshot.status,
        digest=snapshot.digest,
    )
