"""P13 in-memory Project Registry contract proof.

This is separate from app/projects/base.py::ProjectRegistry, which remains a
process-local runtime registry and is not persistent Control Plane authority.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from app.control_registry import canonical_checksum


class ProjectRegistryError(RuntimeError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class ProjectRecord:
    project_id: str
    tenant_id: str
    owner_subject_id: str
    status: str
    aliases: tuple[str, ...]
    legacy_project_key: str
    memberships_ref: str
    version: int
    allowed_actions: tuple[str, ...]
    denied_actions: Mapping[str, Any]
    provenance: Mapping[str, Any]
    checksum: str

    def __post_init__(self) -> None:
        if not self.project_id or not self.tenant_id or not self.owner_subject_id:
            raise ProjectRegistryError("PROJECT_IDENTITY_REQUIRED", "project_id, tenant_id and owner are required")
        if "workspace_id" in self.provenance:
            raise ProjectRegistryError("WORKSPACE_ID_FORBIDDEN", "workspace_id is not a Project Registry identity field")
        expected = canonical_checksum(
            {
                "project_id": self.project_id,
                "tenant_id": self.tenant_id,
                "legacy_project_key": self.legacy_project_key,
                "owner_subject_id": self.owner_subject_id,
                "version": self.version,
            }
        )
        if self.checksum != expected:
            raise ProjectRegistryError("PROJECT_CHECKSUM_MISMATCH", "project checksum does not match canonical identity")

    @classmethod
    def build(
        cls,
        *,
        project_id: str,
        tenant_id: str,
        owner_subject_id: str,
        legacy_project_key: str,
        memberships_ref: str,
        provenance: Mapping[str, Any],
        aliases: tuple[str, ...] = (),
        version: int = 1,
        status: str = "import_preview",
        allowed_actions: tuple[str, ...] = (),
        denied_actions: Mapping[str, Any] | None = None,
    ) -> "ProjectRecord":
        checksum = canonical_checksum(
            {
                "project_id": project_id,
                "tenant_id": tenant_id,
                "legacy_project_key": legacy_project_key,
                "owner_subject_id": owner_subject_id,
                "version": version,
            }
        )
        return cls(
            project_id=project_id,
            tenant_id=tenant_id,
            owner_subject_id=owner_subject_id,
            status=status,
            aliases=aliases,
            legacy_project_key=legacy_project_key,
            memberships_ref=memberships_ref,
            version=version,
            allowed_actions=allowed_actions,
            denied_actions=denied_actions or {},
            provenance=dict(provenance),
            checksum=checksum,
        )

    def public(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "tenant_id": self.tenant_id,
            "owner_subject_id": self.owner_subject_id,
            "status": self.status,
            "aliases": list(self.aliases),
            "legacy_project_key": self.legacy_project_key,
            "memberships_ref": self.memberships_ref,
            "version": self.version,
            "allowed_actions": list(self.allowed_actions),
            "denied_actions": dict(self.denied_actions),
            "provenance": dict(self.provenance),
            "checksum": self.checksum,
        }


class InMemoryProjectRegistry:
    def __init__(self) -> None:
        self._projects: dict[str, ProjectRecord] = {}
        self._aliases: dict[str, str] = {}
        self.new_write_enabled = False
        self.new_read_enabled = False

    def add_preview(self, record: ProjectRecord) -> ProjectRecord:
        if record.project_id in self._projects:
            raise ProjectRegistryError("DUPLICATE_PROJECT_ID", "duplicate immutable project_id")
        for alias in (record.legacy_project_key, *record.aliases):
            if alias in self._aliases:
                raise ProjectRegistryError("DUPLICATE_PROJECT_ALIAS", "duplicate project alias")
        self._projects[record.project_id] = record
        for alias in (record.legacy_project_key, *record.aliases):
            self._aliases[alias] = record.project_id
        return record

    def resolve_alias(self, alias: str) -> ProjectRecord | None:
        project_id = self._aliases.get(alias)
        return self._projects.get(project_id) if project_id else None

    def all(self) -> tuple[ProjectRecord, ...]:
        return tuple(self._projects.values())
