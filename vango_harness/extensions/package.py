from __future__ import annotations

import json
import base64
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


@dataclass(frozen=True)
class ExtensionPackage:
    id: str
    display_name: str
    version: str = "0.1.0"
    enabled: bool = True
    source: str = "builtin"
    project: str = "all"
    skills: tuple[str, ...] = ()
    mcp_servers: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    agent_profiles: tuple[str, ...] = ()
    permission_codes: tuple[str, ...] = ()
    risk_level: str = "low"
    sandbox_profile: str | None = None
    network_access: str = "none"
    network_allowlist: tuple[str, ...] = ()
    signature: dict[str, Any] = field(default_factory=dict)
    compatibility: dict[str, Any] = field(default_factory=dict)
    status: str = "enabled"
    disabled_reason: str | None = None
    validation_errors: tuple[str, ...] = ()

    def to_dict(self, *, admin: bool = False) -> dict[str, Any]:
        data = {
            "id": self.id,
            "display_name": self.display_name,
            "version": self.version,
            "enabled": self.enabled,
            "available": self.enabled and not self.disabled_reason,
            "source": self.source,
            "project": self.project,
            "skills": list(self.skills),
            "mcp_servers": list(self.mcp_servers),
            "tools": list(self.tools),
            "agent_profiles": list(self.agent_profiles),
            "permission_codes": list(self.permission_codes),
            "permissions_are_grants": False,
            "risk_level": self.risk_level,
            "sandbox_profile": self.sandbox_profile,
            "network_access": self.network_access,
            "network_allowlist": list(self.network_allowlist),
            "signature": dict(self.signature),
            "compatibility": dict(self.compatibility),
            "status": self.status,
            "disabled_reason": self.disabled_reason,
        }
        if admin:
            data["validation_errors"] = list(self.validation_errors)
        return data


class ExtensionPackageRegistry:
    def __init__(self, packages: list[ExtensionPackage]):
        self._packages = {package.id: package for package in packages}

    @classmethod
    def from_file(
        cls,
        path: str | Path,
        *,
        skill_store,
        project_keys: list[str] | tuple[str, ...] = (),
        profile_keys: list[str] | tuple[str, ...] = (),
    ) -> "ExtensionPackageRegistry":
        cfg_path = Path(path)
        data: dict[str, Any] = {}
        if cfg_path.exists():
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        explicit = data.get("extensionPackages") or data.get("extension_packages") or []
        packages = [_parse_package(raw) for raw in explicit if isinstance(raw, dict)]
        if not packages:
            packages = _auto_packages(data, skill_store, project_keys=project_keys, profile_keys=profile_keys)
        registry = cls(packages)
        if hasattr(skill_store, "set_package_statuses"):
            skill_store.set_package_statuses(registry.package_statuses())
        return registry

    def all(self) -> list[ExtensionPackage]:
        return sorted(self._packages.values(), key=lambda item: (item.project, item.id))

    def get(self, package_id: str) -> ExtensionPackage | None:
        return self._packages.get(package_id)

    def package_statuses(self) -> dict[str, tuple[bool, str | None]]:
        return {
            item.id: (bool(item.enabled and not item.disabled_reason), item.disabled_reason)
            for item in self._packages.values()
        }

    def admin_packages(self) -> list[dict[str, Any]]:
        return [item.to_dict(admin=True) for item in self.all()]

    def user_packages(self, *, project: str, visible_skill_names: set[str]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for item in self.all():
            if not item.enabled or item.disabled_reason:
                continue
            if item.project not in {"all", "global", "system", project}:
                continue
            if item.skills and not (set(item.skills) & visible_skill_names):
                continue
            rows.append(item.to_dict(admin=False))
        return rows


def _as_tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, list):
        return tuple(str(item) for item in value if item is not None)
    return ()


def _parse_package(raw: dict[str, Any]) -> ExtensionPackage:
    package_id = str(raw.get("id") or "").strip()
    errors: list[str] = []
    if not package_id:
        package_id = "invalid-package"
        errors.append("id is required")
    enabled = bool(raw.get("enabled", True))
    signature = raw.get("signature") or {}
    if not isinstance(signature, dict):
        signature = {}
        errors.append("signature must be an object")
    signature = _verify_package_signature(raw, signature)
    status = "enabled"
    disabled_reason = None
    if not enabled:
        status = "disabled"
        disabled_reason = "package_disabled"
    if signature.get("status") == "invalid":
        status = "disabled"
        disabled_reason = "signature_invalid"
        errors.append("signature status is invalid")
    if signature.get("required") and not signature.get("verified"):
        status = "disabled"
        disabled_reason = "signature_not_verified"
        errors.append("signature is required but not verified")
    return ExtensionPackage(
        id=package_id,
        display_name=str(raw.get("display_name") or raw.get("name") or package_id),
        version=str(raw.get("version") or "0.1.0"),
        enabled=enabled,
        source=str(raw.get("source") or "builtin"),
        project=str(raw.get("project") or "all"),
        skills=_as_tuple(raw.get("skills")),
        mcp_servers=_as_tuple(raw.get("mcp_servers")),
        tools=_as_tuple(raw.get("tools")),
        agent_profiles=_as_tuple(raw.get("agent_profiles")),
        permission_codes=_as_tuple(raw.get("permission_codes")),
        risk_level=str(raw.get("risk_level") or "low"),
        sandbox_profile=str(raw.get("sandbox_profile") or "") or None,
        network_access=str(raw.get("network_access") or "none"),
        network_allowlist=_as_tuple(raw.get("network_allowlist")),
        signature=signature,
        compatibility=dict(raw.get("compatibility") or {}),
        status=status,
        disabled_reason=disabled_reason,
        validation_errors=tuple(errors),
    )


def _auto_packages(
    data: dict[str, Any],
    skill_store,
    *,
    project_keys: list[str] | tuple[str, ...],
    profile_keys: list[str] | tuple[str, ...],
) -> list[ExtensionPackage]:
    projects = list(project_keys) or sorted({getattr(skill, "project", "all") for skill in skill_store.list()})
    server_by_project: dict[str, list[str]] = {}
    for server in data.get("servers") or []:
        if not isinstance(server, dict):
            continue
        project = str(server.get("project") or "all")
        name = str(server.get("name") or "").strip()
        if name:
            server_by_project.setdefault(project, []).append(name)
    packages: list[ExtensionPackage] = []
    for project in projects:
        skills = [skill.name for skill in skill_store.list() if getattr(skill, "project", "all") in {project, "all"}]
        tools: list[str] = []
        permission_codes: list[str] = []
        for skill in skill_store.list():
            if skill.name not in skills:
                continue
            for tool in skill.allowed_tools or []:
                if tool not in tools:
                    tools.append(tool)
            for code in skill.permission_codes or []:
                if code not in permission_codes:
                    permission_codes.append(code)
        if not skills and not server_by_project.get(project):
            continue
        packages.append(
            ExtensionPackage(
                id=f"builtin-{project}",
                display_name=f"{project} capabilities",
                version="0.1.0",
                enabled=True,
                source="builtin",
                project=project,
                skills=tuple(skills),
                mcp_servers=tuple(server_by_project.get(project, ())),
                tools=tuple(tools),
                agent_profiles=tuple(k for k in profile_keys if k == project),
                permission_codes=tuple(permission_codes),
                sandbox_profile="read_only",
                network_access="none",
                signature={"required": False, "status": "unsigned", "sha256": ""},
                compatibility={"min_vango_version": "0.0.1"},
            )
        )
    return packages


def _verify_package_signature(raw: dict[str, Any], signature: dict[str, Any]) -> dict[str, Any]:
    required = bool(signature.get("required", False))
    algorithm = str(signature.get("algorithm") or "").lower()
    payload_hash = _package_payload_hash(raw)
    result = {
        "required": required,
        "status": "unsigned",
        "verified": False,
        "algorithm": algorithm,
        "sha256": payload_hash,
        "key_id": str(signature.get("key_id") or ""),
        "signer": str(signature.get("signer") or "")[:120],
        "secret_included": False,
    }
    if not signature or signature.get("status") == "unsigned":
        return result
    if signature.get("status") == "invalid":
        result["status"] = "invalid"
        result["reason"] = "declared_invalid"
        return result
    if algorithm not in {"ed25519", "ed25519-sha256"}:
        result["status"] = "invalid"
        result["reason"] = "unsupported_signature_algorithm"
        return result
    if str(signature.get("signed_sha256") or "") != payload_hash:
        result["status"] = "invalid"
        result["reason"] = "signed_sha256_mismatch"
        return result
    public_key = str(signature.get("public_key") or "")
    signature_value = str(signature.get("signature") or "")
    if not public_key or not signature_value:
        result["status"] = "invalid"
        result["reason"] = "missing_signature_or_public_key"
        return result
    try:
        Ed25519PublicKey.from_public_bytes(_decode_key(public_key)).verify(
            _decode_key(signature_value),
            f"vango.extension.package-sha256.v1:{payload_hash}".encode("ascii"),
        )
    except (ValueError, InvalidSignature) as exc:
        result["status"] = "invalid"
        result["reason"] = type(exc).__name__
        return result
    result["status"] = "verified"
    result["verified"] = True
    result["reason"] = ""
    return result


def _package_payload_hash(raw: dict[str, Any]) -> str:
    payload = {str(k): v for k, v in raw.items() if k != "signature"}
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _decode_key(value: str) -> bytes:
    try:
        return base64.b64decode(value.strip(), validate=True)
    except Exception:
        return bytes.fromhex(value.strip())
