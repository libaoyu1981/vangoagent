"""CPv2 P13 control-plane registry contract helpers.

P13 is allowed to prove schema, provenance, checksum, legacy mapping and dry-run
import-preview semantics.  It is not allowed to allocate production authoritative
IDs or switch registry read/write flags.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Iterable, Mapping


OBJECT_ADR_APPROVED_FOR_IMPLEMENTATION = True
P13_REGISTRY_CONTRACT_VERSION = "p13.registry.v1"


class ImportDisposition(StrEnum):
    MAPPABLE = "mappable"
    CONFLICT = "conflict"
    QUARANTINE = "quarantine"
    BLOCKED = "blocked"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def canonical_checksum(value: Mapping[str, Any]) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class IdMappingRecord:
    mapping_type: str
    legacy_key: str
    canonical_id: str
    source: str
    checksum: str
    created_by_operation: str
    audit_ref: str
    created_at: str
    version: int = 1
    aliases: tuple[str, ...] = ()
    disposition: ImportDisposition = ImportDisposition.MAPPABLE
    reason: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "disposition", ImportDisposition(self.disposition))
        missing = [
            name
            for name in ("mapping_type", "legacy_key", "canonical_id", "source", "checksum", "created_by_operation", "audit_ref")
            if not getattr(self, name)
        ]
        if missing:
            raise ValueError(f"ID mapping missing fields: {', '.join(missing)}")

    def public(self) -> dict[str, Any]:
        return {
            "mapping_type": self.mapping_type,
            "legacy_key": self.legacy_key,
            "canonical_id": self.canonical_id,
            "source": self.source,
            "checksum": self.checksum,
            "created_by_operation": self.created_by_operation,
            "audit_ref": self.audit_ref,
            "created_at": self.created_at,
            "version": self.version,
            "aliases": list(self.aliases),
            "disposition": self.disposition.value,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class ImportPreviewItem:
    source_kind: str
    source_key: str
    disposition: ImportDisposition
    reason: str
    mapping: IdMappingRecord | None = None
    opaque_ref: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "disposition", ImportDisposition(self.disposition))

    def public(self) -> dict[str, Any]:
        return {
            "source_kind": self.source_kind,
            "source_key": self.source_key,
            "disposition": self.disposition.value,
            "reason": self.reason,
            "mapping": self.mapping.public() if self.mapping else None,
            "opaque_ref": self.opaque_ref,
        }


@dataclass(frozen=True, slots=True)
class ImportPreviewReport:
    items: tuple[ImportPreviewItem, ...]
    write_performed: bool = False
    registry_new_write_enabled: bool = False
    registry_new_read_enabled: bool = False
    contract_version: str = P13_REGISTRY_CONTRACT_VERSION

    def counts(self) -> dict[str, int]:
        out = {item.value: 0 for item in ImportDisposition}
        for item in self.items:
            out[item.disposition.value] += 1
        return out

    def public(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "write_performed": self.write_performed,
            "registry_new_write_enabled": self.registry_new_write_enabled,
            "registry_new_read_enabled": self.registry_new_read_enabled,
            "counts": self.counts(),
            "items": [item.public() for item in self.items],
        }


def mapping_record(
    *,
    mapping_type: str,
    legacy_key: str,
    canonical_id: str,
    source_payload: Mapping[str, Any],
    source: str,
    created_by_operation: str,
    audit_ref: str,
    aliases: Iterable[str] = (),
    reason: str = "approved_id_map",
) -> IdMappingRecord:
    return IdMappingRecord(
        mapping_type=mapping_type,
        legacy_key=legacy_key,
        canonical_id=canonical_id,
        source=source,
        checksum=canonical_checksum(source_payload),
        created_by_operation=created_by_operation,
        audit_ref=audit_ref,
        created_at=_now(),
        aliases=tuple(str(item) for item in aliases),
        reason=reason,
    )


def build_import_preview(
    *,
    project_sources: Iterable[Mapping[str, Any]],
    profile_sources: Iterable[Mapping[str, Any]],
    approved_project_id_map: Mapping[str, str],
    approved_profile_agent_map: Mapping[str, tuple[str, str]],
    created_by_operation: str,
    audit_ref: str,
) -> ImportPreviewReport:
    """Create dry-run mapping preview without writing authoritative IDs.

    Unknown owner/scope/environment entries go to quarantine.  Missing approved
    mappings are blocked.  Duplicate legacy project aliases with different
    canonical IDs are conflicts.  This function never guesses IDs from display
    names, slugs, route aliases or profile names.
    """

    items: list[ImportPreviewItem] = []
    seen_project_ids: dict[str, str] = {}
    for source in project_sources:
        legacy_key = str(source.get("legacy_project_key") or "")
        opaque_ref = f"project-source:{canonical_checksum({'legacy_project_key': legacy_key})[:12]}"
        if not source.get("tenant_id") or not source.get("owner_subject_id"):
            items.append(
                ImportPreviewItem("project", legacy_key or "unknown", ImportDisposition.QUARANTINE, "unknown owner/scope/environment", opaque_ref=opaque_ref)
            )
            continue
        canonical_id = approved_project_id_map.get(legacy_key)
        if not canonical_id:
            items.append(
                ImportPreviewItem("project", legacy_key or "unknown", ImportDisposition.BLOCKED, "missing approved legacy_project_key→project_id map", opaque_ref=opaque_ref)
            )
            continue
        previous = seen_project_ids.get(legacy_key)
        if previous and previous != canonical_id:
            items.append(
                ImportPreviewItem("project", legacy_key, ImportDisposition.CONFLICT, "duplicate legacy project key maps to different project IDs", opaque_ref=opaque_ref)
            )
            continue
        seen_project_ids[legacy_key] = canonical_id
        mapping = mapping_record(
            mapping_type="legacy_project_key→project_id",
            legacy_key=legacy_key,
            canonical_id=canonical_id,
            source_payload=source,
            source="legacy_project_fact",
            created_by_operation=created_by_operation,
            audit_ref=audit_ref,
            aliases=tuple(str(item) for item in source.get("aliases") or ()),
        )
        items.append(ImportPreviewItem("project", legacy_key, ImportDisposition.MAPPABLE, "approved ID map", mapping=mapping, opaque_ref=opaque_ref))

    for source in profile_sources:
        profile_key = str(source.get("profile_key") or "")
        opaque_ref = f"profile-source:{canonical_checksum({'profile_key': profile_key})[:12]}"
        if not source.get("tenant_id") or not source.get("project_id"):
            items.append(
                ImportPreviewItem("profile", profile_key or "unknown", ImportDisposition.QUARANTINE, "unknown owner/scope/environment", opaque_ref=opaque_ref)
            )
            continue
        mapped = approved_profile_agent_map.get(profile_key)
        if not mapped:
            items.append(
                ImportPreviewItem("profile", profile_key or "unknown", ImportDisposition.BLOCKED, "missing approved profile_key→agent_id/bootstrap revision map", opaque_ref=opaque_ref)
            )
            continue
        agent_id, revision_id = mapped
        mapping = mapping_record(
            mapping_type="profile_key→agent_id/bootstrap_revision",
            legacy_key=profile_key,
            canonical_id=f"{agent_id}:{revision_id}",
            source_payload=source,
            source="legacy_profile_fact",
            created_by_operation=created_by_operation,
            audit_ref=audit_ref,
        )
        items.append(ImportPreviewItem("profile", profile_key, ImportDisposition.MAPPABLE, "approved ID map", mapping=mapping, opaque_ref=opaque_ref))

    return ImportPreviewReport(items=tuple(items))
