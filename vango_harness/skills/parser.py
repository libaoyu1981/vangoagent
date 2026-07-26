from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .manifest import ContextPolicy, SkillManifest, parse_skill_manifest


@dataclass
class Skill:
    name: str
    description: str
    body: str
    allowed_tools: list[str] | None = None
    license: str | None = None
    path: str = ""
    display_name: str = ""
    version: str = "0.1.0"
    package: str = "legacy"
    project: str = "all"
    scope: str = "global"
    enabled: bool = True
    activation: dict[str, Any] = field(default_factory=dict)
    permission_codes: list[str] = field(default_factory=list)
    data_domains: list[str] = field(default_factory=list)
    risk_level: str = "low"
    requires_approval: bool = False
    sandbox_profile: str | None = None
    network_access: str = "none"
    network_allowlist: list[str] = field(default_factory=list)
    context_policy: ContextPolicy = field(default_factory=ContextPolicy)
    assets: list[dict[str, Any]] = field(default_factory=list)
    security: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    source: str = "builtin"
    compatibility: str | None = None
    relative_path: str = ""
    schema_version: int = 1
    validation_errors: list[str] = field(default_factory=list)
    disabled_reason: str | None = None
    override_of: str | None = None

    @property
    def active(self) -> bool:
        return self.enabled and not self.disabled_reason

    @classmethod
    def from_manifest(cls, manifest: SkillManifest) -> "Skill":
        return cls(
            name=manifest.name,
            description=manifest.description,
            body=manifest.body,
            allowed_tools=list(manifest.allowed_tools) if manifest.allowed_tools is not None else None,
            license=manifest.license,
            path=manifest.path,
            display_name=manifest.display_name,
            version=manifest.version,
            package=manifest.package,
            project=manifest.project,
            scope=manifest.scope,
            enabled=manifest.enabled,
            activation=dict(manifest.activation),
            permission_codes=list(manifest.permission_codes),
            data_domains=list(manifest.data_domains),
            risk_level=manifest.risk_level,
            requires_approval=manifest.requires_approval,
            sandbox_profile=manifest.sandbox_profile,
            network_access=manifest.network_access,
            network_allowlist=list(manifest.network_allowlist),
            context_policy=manifest.context_policy,
            assets=[dict(item) for item in manifest.assets],
            security=dict(manifest.security),
            metadata=dict(manifest.metadata),
            source=manifest.source,
            compatibility=manifest.compatibility,
            relative_path=manifest.relative_path,
            schema_version=manifest.schema_version,
            validation_errors=list(manifest.validation_errors),
            disabled_reason=manifest.disabled_reason,
            override_of=manifest.override_of,
        )

    def to_manifest(self) -> SkillManifest:
        return SkillManifest(
            schema_version=self.schema_version,
            name=self.name,
            display_name=self.display_name or self.name,
            description=self.description,
            body=self.body,
            version=self.version,
            package=self.package,
            project=self.project,
            scope=self.scope,
            enabled=self.enabled,
            activation=dict(self.activation or {}),
            allowed_tools=tuple(self.allowed_tools) if self.allowed_tools is not None else None,
            permission_codes=tuple(self.permission_codes or ()),
            data_domains=tuple(self.data_domains or ()),
            risk_level=self.risk_level,
            requires_approval=self.requires_approval,
            sandbox_profile=self.sandbox_profile,
            network_access=self.network_access,
            network_allowlist=tuple(self.network_allowlist or ()),
            context_policy=self.context_policy,
            assets=tuple(dict(item) for item in self.assets or ()),
            security=dict(self.security or {}),
            metadata=dict(self.metadata or {}),
            license=self.license,
            compatibility=self.compatibility,
            path=self.path,
            relative_path=self.relative_path,
            source=self.source,
            validation_errors=tuple(self.validation_errors or ()),
            disabled_reason=self.disabled_reason,
            override_of=self.override_of,
        )

    def to_dict(self, *, admin: bool = False) -> dict[str, Any]:
        return self.to_manifest().to_dict(admin=admin)


def parse_skill_md(text: str, path: str = "", *, root: str | None = None) -> Skill:
    manifest = parse_skill_manifest(text, path=path, root=root)
    if manifest.disabled_reason:
        detail = "; ".join(manifest.validation_errors) or manifest.disabled_reason
        raise ValueError(detail)
    return Skill.from_manifest(manifest)


def parse_skill_md_relaxed(text: str, path: str = "", *, root: str | None = None) -> Skill:
    return Skill.from_manifest(parse_skill_manifest(text, path=path, root=root))
