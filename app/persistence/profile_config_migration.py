"""P14 Profile / Config migration contract proof.

legacy profile_key -> agent_id/bootstrap revision must use an audited map only;
display name, slug, route alias or legacy profile name guessing is fail-close.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from app.control_registry import canonical_checksum
from app.persistence.control_object_migration import (
    ControlObjectSnapshot,
    MigrationCheckpoint,
    MigrationDisposition,
    MigrationFamily,
    MigrationMode,
    MigrationReport,
    MigrationResultItem,
)


@dataclass(frozen=True, slots=True)
class ProfileConfigMigrationRecord:
    profile_key: str
    tenant_id: str | None
    project_id: str | None
    config: Mapping[str, Any]
    classification: str | None = "internal"
    residency: str | None = "fixture"
    unmapped_fields: tuple[str, ...] = ()

    def snapshot(self) -> ControlObjectSnapshot:
        checksum = canonical_checksum(self.config)
        return ControlObjectSnapshot(
            family=MigrationFamily.PROFILE_CONFIG,
            legacy_id=self.profile_key,
            tenant_id=self.tenant_id,
            project_id=self.project_id,
            resource_type="profile_config",
            resource_id=self.profile_key,
            version="bootstrap",
            status="import_preview",
            digest=checksum,
            metadata={"profile_key": self.profile_key, "config_checksum": checksum, "unmapped_fields": list(self.unmapped_fields)},
            classification=self.classification,
            residency=self.residency,
        )


def build_profile_config_migration_preview(
    records: Iterable[ProfileConfigMigrationRecord],
    *,
    approved_profile_agent_map: Mapping[str, tuple[str, str]],
) -> MigrationReport:
    items: list[MigrationResultItem] = []
    for record in records:
        snapshot = record.snapshot()
        if not record.tenant_id or not record.project_id:
            items.append(_item(snapshot, MigrationDisposition.QUARANTINE, "unknown owner/scope/environment"))
            continue
        if record.unmapped_fields:
            items.append(_item(snapshot, MigrationDisposition.BLOCKED, "unmapped config fields fail-close"))
            continue
        mapped = approved_profile_agent_map.get(record.profile_key)
        if not mapped:
            items.append(_item(snapshot, MigrationDisposition.BLOCKED, "missing audited profile_key->agent_id/bootstrap revision map"))
            continue
        agent_id, revision_id = mapped
        items.append(_item(snapshot, MigrationDisposition.MAPPABLE, "bootstrap revision mapping proof", canonical_id=f"{agent_id}:{revision_id}"))
    return MigrationReport(
        family=MigrationFamily.PROFILE_CONFIG,
        mode=MigrationMode.DRY_RUN,
        items=tuple(items),
        checkpoint=MigrationCheckpoint(
            checkpoint_id="profile-config-preview",
            family=MigrationFamily.PROFILE_CONFIG,
            source_version="legacy-profile-config",
            target_version="p13-agent-revision",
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
        family=MigrationFamily.PROFILE_CONFIG,
        source_key=snapshot.legacy_id,
        disposition=disposition,
        reason=reason,
        canonical_id=canonical_id,
        tenant_id=snapshot.tenant_id,
        project_id=snapshot.project_id,
        resource_id=snapshot.resource_id,
        version=snapshot.version,
        status=snapshot.status,
        digest=snapshot.digest,
    )
