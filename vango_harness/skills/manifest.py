from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from vango_harness.tools.base import NETWORK_ACCESS_LEVELS, SANDBOX_PROFILES

_FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_NAME_CHARS = re.compile(r"^[a-z0-9-]+$")
_SEMVER_LIKE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][A-Za-z0-9_.-]+)?$")
_VALID_SCOPES = {"global", "project", "profile", "user"}
# 项目名不再硬编码白名单（加项目=注册 Project，不必改 parser）；只校验为 kebab-case 或保留字 all
_VALID_RISKS = {"low", "medium", "high"}
_VALID_SIGNATURE_STATUS = {"unsigned", "valid", "invalid", "missing", "disabled_by_policy"}


@dataclass(frozen=True)
class ContextPolicy:
    inject_body: bool = True
    max_body_chars: int | None = None
    tool_optional: bool = False
    trust_level: str = "system_configured"

    def to_dict(self) -> dict[str, Any]:
        return {
            "inject_body": self.inject_body,
            "max_body_chars": self.max_body_chars,
            "tool_optional": self.tool_optional,
            "trust_level": self.trust_level,
        }


@dataclass(frozen=True)
class SkillManifest:
    schema_version: int
    name: str
    display_name: str
    description: str
    body: str
    version: str = "0.1.0"
    package: str = "legacy"
    project: str = "all"
    scope: str = "global"
    enabled: bool = True
    activation: dict[str, Any] = field(default_factory=dict)
    allowed_tools: tuple[str, ...] | None = None
    permission_codes: tuple[str, ...] = ()
    data_domains: tuple[str, ...] = ()
    risk_level: str = "low"
    requires_approval: bool = False
    sandbox_profile: str | None = None
    network_access: str = "none"
    network_allowlist: tuple[str, ...] = ()
    context_policy: ContextPolicy = field(default_factory=ContextPolicy)
    assets: tuple[dict[str, Any], ...] = ()
    security: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    license: str | None = None
    compatibility: str | None = None
    path: str = ""
    relative_path: str = ""
    source: str = "builtin"
    validation_errors: tuple[str, ...] = ()
    disabled_reason: str | None = None
    override_of: str | None = None

    @property
    def active(self) -> bool:
        return self.enabled and not self.disabled_reason

    def to_dict(self, *, admin: bool = False) -> dict[str, Any]:
        data = {
            "schema_version": self.schema_version,
            "name": self.name,
            "display_name": self.display_name,
            "description": self.description,
            "version": self.version,
            "package": self.package,
            "project": self.project,
            "scope": self.scope,
            "enabled": self.enabled,
            "available": self.active,
            "activation": dict(self.activation),
            "allowed_tools": list(self.allowed_tools) if self.allowed_tools is not None else None,
            "permission_codes": list(self.permission_codes),
            "data_domains": list(self.data_domains),
            "risk_level": self.risk_level,
            "requires_approval": self.requires_approval,
            "sandbox_profile": self.sandbox_profile,
            "network_access": self.network_access,
            "network_allowlist": list(self.network_allowlist),
            "context_policy": self.context_policy.to_dict(),
            "assets": [dict(item) for item in self.assets],
            "security": dict(self.security),
            "metadata": dict(self.metadata),
            "license": self.license,
            "compatibility": self.compatibility,
            "source": self.source,
            "path": self.relative_path or self.path,
            "disabled_reason": self.disabled_reason,
        }
        if admin:
            data["validation_errors"] = list(self.validation_errors)
            data["override_of"] = self.override_of
        return data


def _as_bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if not text:
        return default
    return text not in {"0", "false", "no", "off"}


def _as_str_tuple(value: Any, field_name: str, errors: list[str]) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value.strip(),) if value.strip() else ()
    if not isinstance(value, list):
        errors.append(f"{field_name} must be a list")
        return ()
    out: list[str] = []
    for item in value:
        text = str(item).strip()
        if text:
            out.append(text)
    return tuple(out)


def _valid_name(value: str) -> bool:
    return (
        1 <= len(value) <= 64
        and bool(_NAME_CHARS.fullmatch(value))
        and not value.startswith("-")
        and not value.endswith("-")
        and "--" not in value
    )


def _coalesce(*values: Any) -> Any:
    for value in values:
        if value is not None:
            return value
    return None


def _parse_metadata(meta: dict[str, Any], errors: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
    raw = meta.get("metadata") or {}
    if raw and not isinstance(raw, dict):
        errors.append("metadata must be an object")
        return {}, {}
    metadata = dict(raw) if isinstance(raw, dict) else {}
    raw_vango = metadata.get("vango") or {}
    if raw_vango and not isinstance(raw_vango, dict):
        errors.append("metadata.vango must be an object")
        return metadata, {}
    return metadata, dict(raw_vango) if isinstance(raw_vango, dict) else {}


def _relative_path(path: str, root: str | None) -> str:
    if not path:
        return ""
    p = Path(path).resolve()
    if root:
        try:
            return str(p.relative_to(Path(root).resolve())).replace("\\", "/")
        except ValueError:
            pass
    return p.name


def _source_from_path(path: str) -> str:
    parts = {part.lower() for part in Path(path).parts}
    if "custom" in parts:
        return "custom"
    return "builtin"


def _infer_project(meta: dict[str, Any], vango_meta: dict[str, Any], path: str, name: str) -> str:
    explicit = str(_coalesce(meta.get("project"), vango_meta.get("project")) or "").strip()
    if explicit:
        return explicit
    probe = f"{path}/{name}".lower()
    if "yanchang" in probe:
        return "yanchang"
    if "biao" in probe:
        return "biao"
    return "all"


def _infer_scope(schema_version: int, project: str, meta: dict[str, Any], vango_meta: dict[str, Any]) -> str:
    explicit = str(_coalesce(meta.get("scope"), vango_meta.get("scope")) or "").strip()
    if explicit:
        return explicit
    if schema_version == 1:
        return "project" if project not in {"all", "global", "system"} else "global"
    return "project"


def _infer_package(meta: dict[str, Any], vango_meta: dict[str, Any], project: str) -> str:
    explicit = str(_coalesce(meta.get("package"), vango_meta.get("package")) or "").strip()
    if explicit:
        return explicit
    if project in {"biao", "yanchang"}:
        return f"builtin-{project}"
    return "legacy"


def _parse_context_policy(meta: dict[str, Any], vango_meta: dict[str, Any], schema_version: int, errors: list[str]) -> ContextPolicy:
    raw = _coalesce(meta.get("context_policy"), vango_meta.get("context_policy")) or {}
    if raw and not isinstance(raw, dict):
        errors.append("context_policy must be an object")
        raw = {}
    max_body = raw.get("max_body_chars")
    max_body_chars: int | None = None
    if max_body is not None:
        try:
            max_body_chars = int(max_body)
            if max_body_chars <= 0:
                raise ValueError
        except Exception:
            errors.append("context_policy.max_body_chars must be a positive integer")
            max_body_chars = None
    # v1 must not gain a default body limit.
    if schema_version == 1 and "max_body_chars" not in raw:
        max_body_chars = None
    return ContextPolicy(
        inject_body=_as_bool(raw.get("inject_body"), True),
        max_body_chars=max_body_chars,
        tool_optional=_as_bool(raw.get("tool_optional"), False),
        trust_level=str(raw.get("trust_level") or "system_configured"),
    )


def _validate_assets(raw_assets: Any, errors: list[str]) -> tuple[dict[str, Any], ...]:
    if raw_assets is None:
        return ()
    if not isinstance(raw_assets, list):
        errors.append("assets must be a list")
        return ()
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_assets):
        if not isinstance(item, dict):
            errors.append(f"assets[{idx}] must be an object")
            continue
        raw_path = str(item.get("path") or "").strip()
        if not raw_path:
            errors.append(f"assets[{idx}].path is required")
            continue
        p = Path(raw_path)
        if p.is_absolute() or ".." in p.parts:
            errors.append(f"assets[{idx}].path escapes skill directory")
            continue
        safe = dict(item)
        safe["inject"] = _as_bool(safe.get("inject"), False)
        out.append(safe)
    return tuple(out)


def parse_skill_manifest(text: str, *, path: str = "", root: str | None = None) -> SkillManifest:
    errors: list[str] = []
    match = _FRONTMATTER.match(text)
    if not match:
        raise ValueError("SKILL.md missing frontmatter")
    meta = yaml.safe_load(match.group(1)) or {}
    if not isinstance(meta, dict):
        raise ValueError("frontmatter must be a mapping")
    metadata, vango_meta = _parse_metadata(meta, errors)

    schema_version = int(meta.get("schema_version") or 1)
    body = text[match.end():].strip()
    name = str(meta.get("name") or "").strip()
    if not _valid_name(name):
        errors.append("name must be 1-64 chars, lower-case kebab-case, and cannot start/end with or repeat hyphens")
    if path:
        parent_name = Path(path).name
        if parent_name and name and parent_name != name:
            errors.append("name must match parent directory")

    description = str(meta.get("description") or "").strip()
    if not description or len(description) > 1024:
        errors.append("description is required and must be 1-1024 chars")

    compatibility = str(meta.get("compatibility") or "").strip()
    if len(compatibility) > 500:
        errors.append("compatibility must be 500 chars or fewer")

    allowed_raw = meta.get("allowed-tools", meta.get("allowed_tools"))
    allowed_tools: tuple[str, ...] | None
    if allowed_raw is None:
        allowed_tools = None
    elif isinstance(allowed_raw, str):
        allowed_tools = tuple(item.strip() for item in allowed_raw.split() if item.strip())
    elif isinstance(allowed_raw, list):
        allowed_tools = tuple(str(item).strip() for item in allowed_raw if str(item).strip())
    else:
        errors.append("allowed-tools must be a string or list")
        allowed_tools = None

    project = _infer_project(meta, vango_meta, path, name)
    # 项目名做格式校验即可（kebab-case 或保留字 all）；加项目=注册 Project，不必回来改白名单。
    if project != "all" and not _valid_name(project):
        errors.append(f"invalid project name: {project}")
    scope = _infer_scope(schema_version, project, meta, vango_meta)
    if scope not in _VALID_SCOPES:
        errors.append(f"unsupported scope: {scope}")
    version = str(_coalesce(meta.get("version"), vango_meta.get("version"), ("0.1.0" if schema_version == 1 else "")) or "").strip()
    if not version:
        version = "0.1.0"
    if schema_version >= 2 and not _SEMVER_LIKE.match(version):
        errors.append("version must be semver-like")

    risk_level = str(_coalesce(meta.get("risk_level"), vango_meta.get("risk_level"), "low") or "low").strip().lower()
    if risk_level not in _VALID_RISKS:
        errors.append(f"unsupported risk_level: {risk_level}")
        risk_level = "medium"

    context_policy = _parse_context_policy(meta, vango_meta, schema_version, errors)
    if context_policy.max_body_chars is not None and len(body) > context_policy.max_body_chars:
        errors.append("body exceeds context_policy.max_body_chars")

    security = _coalesce(meta.get("security"), vango_meta.get("security")) or {}
    if security and not isinstance(security, dict):
        errors.append("security must be an object")
        security = {}
    signature_status = str(security.get("signature_status") or "unsigned").strip()
    if signature_status not in _VALID_SIGNATURE_STATUS:
        errors.append(f"unsupported signature_status: {signature_status}")
    if signature_status == "invalid":
        errors.append("signature_status is invalid")
    sandbox_profile = str(
        meta.get("sandbox_profile")
        or vango_meta.get("sandbox_profile")
        or security.get("sandbox_profile")
        or security.get("sandbox")
        or ""
    ).strip()
    if sandbox_profile and sandbox_profile not in SANDBOX_PROFILES:
        errors.append(f"unsupported sandbox_profile: {sandbox_profile}")
        sandbox_profile = ""
    if risk_level == "high" and not sandbox_profile:
        errors.append("high-risk skill must declare security.sandbox_profile")
    network_access = str(_coalesce(meta.get("network_access"), vango_meta.get("network_access"), security.get("network_access"), "none") or "none").strip()
    if network_access not in NETWORK_ACCESS_LEVELS:
        errors.append(f"unsupported network_access: {network_access}")
        network_access = "none"
    network_allowlist = _as_str_tuple(
        _coalesce(meta.get("network_allowlist"), vango_meta.get("network_allowlist"), security.get("network_allowlist")),
        "network_allowlist",
        errors,
    )
    if network_access == "allowlist" and not network_allowlist:
        errors.append("network_access=allowlist requires security.network_allowlist")

    activation = _coalesce(meta.get("activation"), vango_meta.get("activation")) or {}
    if activation and not isinstance(activation, dict):
        errors.append("activation must be an object")
        activation = {}

    assets = _validate_assets(_coalesce(meta.get("assets"), vango_meta.get("assets")), errors)
    permission_codes = _as_str_tuple(
        _coalesce(meta.get("permission_codes"), vango_meta.get("permission_codes")),
        "permission_codes",
        errors,
    )
    data_domains = _as_str_tuple(
        _coalesce(meta.get("data_domains"), vango_meta.get("data_domains")),
        "data_domains",
        errors,
    )
    requires_approval = _as_bool(
        _coalesce(meta.get("requires_approval"), vango_meta.get("requires_approval")),
        False,
    )
    enabled = _as_bool(_coalesce(meta.get("enabled"), vango_meta.get("enabled")), True)
    disabled_reason = None
    if not enabled:
        disabled_reason = "disabled_by_manifest"
    elif errors:
        disabled_reason = "validation_error"

    display_name = str(_coalesce(meta.get("display_name"), vango_meta.get("display_name"), name) or name).strip() or name
    return SkillManifest(
        schema_version=schema_version,
        name=name or f"invalid-{abs(hash(path))}",
        display_name=display_name,
        description=description,
        body=body,
        version=version,
        package=_infer_package(meta, vango_meta, project),
        project=project,
        scope=scope,
        enabled=enabled,
        activation=dict(activation),
        allowed_tools=allowed_tools,
        permission_codes=permission_codes,
        data_domains=data_domains,
        risk_level=risk_level,
        requires_approval=requires_approval,
        sandbox_profile=sandbox_profile or None,
        network_access=network_access,
        network_allowlist=network_allowlist,
        context_policy=context_policy,
        assets=assets,
        security=dict(security),
        metadata=metadata,
        license=meta.get("license"),
        compatibility=compatibility or None,
        path=path,
        relative_path=_relative_path(path, root),
        source=_source_from_path(path),
        validation_errors=tuple(errors),
        disabled_reason=disabled_reason,
    )
