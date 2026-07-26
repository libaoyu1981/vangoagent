"""P14 Skill/MCP/Automation/IM resource migration contract proof.

External old ID as alias only; canonical resource_id/version/owner/scope and
SecretRef/dependency metadata are required.  This module records proof metrics
including write_amplification but performs no real dual-write.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from app.persistence.control_object_migration import (
    DualReadWriteMetrics,
    MigrationCheckpoint,
    MigrationDisposition,
    MigrationFamily,
    MigrationMode,
    MigrationReport,
    MigrationResultItem,
    canonical_digest,
)


@dataclass(frozen=True, slots=True)
class ResourceAliasMigrationRecord:
    family_kind: str
    old_external_id: str
    resource_id: str | None
    tenant_id: str | None
    project_id: str | None
    owner_subject_id: str | None
    version: str
    status: str
    dependencies: Mapping[str, str]
    secret_refs: Mapping[str, str]
    classification: str | None = "internal"
    residency: str | None = "fixture"

    def digest(self) -> str:
        return canonical_digest(
            {
                "family_kind": self.family_kind,
                "old_external_id": self.old_external_id,
                "resource_id": self.resource_id,
                "tenant_id": self.tenant_id,
                "project_id": self.project_id,
                "version": self.version,
                "status": self.status,
                "dependencies": dict(self.dependencies),
                "secret_ref_keys": sorted(self.secret_refs),
            }
        )


def build_resource_alias_migration_preview(records: Iterable[ResourceAliasMigrationRecord]) -> MigrationReport:
    items: list[MigrationResultItem] = []
    for record in records:
        if not all((record.tenant_id, record.project_id, record.owner_subject_id, record.resource_id)):
            items.append(_item(record, MigrationDisposition.QUARANTINE, "unknown owner/scope/resource identity"))
            continue
        if record.dependencies and not record.secret_refs and record.family_kind in {"mcp", "skill", "automation", "im"}:
            items.append(_item(record, MigrationDisposition.BLOCKED, "dependency requires SecretRef metadata"))
            continue
        items.append(_item(record, MigrationDisposition.MAPPABLE, "external old ID as alias", canonical_id=record.resource_id))
    blocked = sum(1 for item in items if item.disposition == MigrationDisposition.BLOCKED)
    return MigrationReport(
        family=MigrationFamily.SKILL_MCP_AUTOMATION_IM,
        mode=MigrationMode.DRY_RUN,
        items=tuple(items),
        checkpoint=MigrationCheckpoint(
            checkpoint_id="skill-mcp-automation-im-preview",
            family=MigrationFamily.SKILL_MCP_AUTOMATION_IM,
            source_version="legacy-resource-alias",
            target_version="p13-resource-id",
        ),
        metrics=DualReadWriteMetrics(
            unmapped_count=blocked,
            write_amplification=1.0,
            max_dual_write_window="not_started",
            auto_stop_threshold=0,
        ),
        write_performed=False,
        cutover_allowed=False,
    )


def _item(
    record: ResourceAliasMigrationRecord,
    disposition: MigrationDisposition,
    reason: str,
    *,
    canonical_id: str | None = None,
) -> MigrationResultItem:
    return MigrationResultItem(
        family=MigrationFamily.SKILL_MCP_AUTOMATION_IM,
        source_key=record.old_external_id,
        disposition=disposition,
        reason=reason,
        canonical_id=canonical_id,
        tenant_id=record.tenant_id,
        project_id=record.project_id,
        resource_id=record.resource_id,
        version=record.version,
        status=record.status,
        digest=record.digest(),
    )
