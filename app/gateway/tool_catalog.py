from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from app.gateway.permission_catalog import AGENT_PERMISSION_CATALOG, AgentPermission


@dataclass(frozen=True)
class ToolCatalogEntry:
    tool_name: str
    display_name: str
    project_code: str
    required_permission: str
    group: str
    action: str
    risk_level: str
    data_domains: tuple[str, ...]
    supports_audit: bool
    supports_rls: bool
    enabled: bool
    sort: int
    surface: str = "tool"
    description: str = ""
    side_effect: str = "read"
    requires_approval: bool = False
    audit_level: str = "standard"
    sandbox_profile: str | None = "read_only"
    network_access: str = "none"
    network_allowlist: tuple[str, ...] = ()
    network_deny_reason: str = ""
    disabled_reason: str = ""

    def to_dict(self) -> dict:
        return {
            "tool_name": self.tool_name,
            "display_name": self.display_name,
            "project_code": self.project_code,
            "required_permission": self.required_permission,
            "group": self.group,
            "action": self.action,
            "risk_level": self.risk_level,
            "data_domains": list(self.data_domains),
            "supports_audit": self.supports_audit,
            "supports_rls": self.supports_rls,
            "enabled": self.enabled,
            "sort": self.sort,
            "surface": self.surface,
            "description": self.description,
            "side_effect": self.side_effect,
            "requires_approval": self.requires_approval,
            "audit_level": self.audit_level,
            "sandbox_profile": self.sandbox_profile,
            "network_access": self.network_access,
            "network_allowlist": list(self.network_allowlist),
            "network_deny_reason": self.network_deny_reason,
            "disabled_reason": self.disabled_reason,
        }


def _catalog_entries(catalog: Iterable[AgentPermission]) -> list[ToolCatalogEntry]:
    entries: list[ToolCatalogEntry] = []
    for item in sorted(catalog, key=lambda p: (p.sort, p.code)):
        for tool in item.tools:
            entries.append(
                ToolCatalogEntry(
                    tool_name=tool,
                    display_name=item.name,
                    project_code=item.project,
                    required_permission=item.code,
                    group=item.group,
                    action=item.action,
                    risk_level=item.risk_level,
                    data_domains=item.data_domains,
                    supports_audit=item.supports_audit,
                    supports_rls=item.supports_rls,
                    enabled=item.enabled,
                    sort=item.sort,
                    surface=item.surface,
                    description=item.description,
                    side_effect=item.side_effect,
                    requires_approval=item.requires_approval,
                    audit_level=item.audit_level,
                    sandbox_profile=item.sandbox_profile,
                    network_access=item.network_access,
                    network_allowlist=item.network_allowlist,
                    network_deny_reason=item.network_deny_reason,
                    disabled_reason=item.disabled_reason,
                )
            )
    return entries


def list_tool_catalog(
    project_code: str | None = None,
    *,
    include_system: bool = False,
    include_disabled: bool = True,
    catalog: Iterable[AgentPermission] = AGENT_PERMISSION_CATALOG,
) -> list[dict]:
    entries = []
    for entry in _catalog_entries(catalog):
        if project_code and entry.project_code != project_code:
            if not (include_system and entry.project_code == "system"):
                continue
        if not include_disabled and not entry.enabled:
            continue
        entries.append(entry.to_dict())
    return entries


def tool_names_for_permissions(permission_codes: Iterable[str]) -> tuple[str, ...]:
    """模型可调用的工具名（供 Agent Profile.tool_names 展示）。

    只收 surface=="tool" 的条目：HTTP 能力句柄（如 yc_weighbill_write）由 HTTP 端点
    用 permission code 门控，模型不可直呼，因此不应出现在 Profile 的工具清单里。
    """
    wanted = set(permission_codes)
    names: list[str] = []
    for item in sorted(AGENT_PERMISSION_CATALOG, key=lambda p: (p.sort, p.code)):
        if item.code in wanted and item.surface == "tool":
            for tool in item.tools:
                if tool not in names:
                    names.append(tool)
    return tuple(names)


def permission_codes_for_project(project_code: str, *, include_system: bool = True) -> tuple[str, ...]:
    codes = []
    for item in sorted(AGENT_PERMISSION_CATALOG, key=lambda p: (p.sort, p.code)):
        if item.project == project_code or (include_system and item.project == "system"):
            codes.append(item.code)
    return tuple(codes)
