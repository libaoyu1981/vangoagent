"""Tenant context and RLS startup policy helpers."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from vango_harness.context import Identity, TenantContext


class TenantPolicyError(RuntimeError):
    """Raised when a request or startup config lacks required tenant safety."""


def _cfg_get(config: dict, *path: str, default=None):
    cur: Any = config
    for key in path:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(key)
    return default if cur is None else cur


def _header(headers: Mapping[str, str] | None, name: str) -> str:
    if not headers:
        return ""
    value = headers.get(name) or headers.get(name.lower()) or headers.get(name.upper()) or ""
    return str(value).strip()


def _clean(value) -> str:
    return str(value).strip() if value not in (None, "") else ""


def is_real_or_production(config: dict, auth_mode: str | None = None) -> bool:
    mode = (auth_mode or _cfg_get(config, "yudao", "auth_mode", default="mock") or "mock").lower()
    env = str(_cfg_get(config, "environment", default="") or _cfg_get(config, "app", "environment", default="")).lower()
    return mode == "real" or env in {"prod", "production"}


def validate_rls_startup_policy(config: dict) -> bool:
    """Return rls_allow_unscoped after enforcing real/production fail-close."""
    allow = bool(_cfg_get(config, "security", "rls_allow_unscoped", default=True))
    dangerous = bool(_cfg_get(config, "security", "allow_dangerous_rls_unscoped_in_real", default=False))
    if is_real_or_production(config) and allow and not dangerous:
        raise TenantPolicyError(
            "Refusing to start: real/production auth with security.rls_allow_unscoped=true. "
            "Set security.rls_allow_unscoped=false, or explicitly set "
            "security.allow_dangerous_rls_unscoped_in_real=true for a temporary unsafe override."
        )
    return allow


def tenant_context_from_identity(
    identity: Identity,
    config: dict,
    headers: Mapping[str, str] | None = None,
    auth_mode: str | None = None,
) -> TenantContext:
    attrs = identity.attrs or {}
    tenant_id = _clean(attrs.get("tenant_id"))
    source = _clean(attrs.get("tenant_source")) or "yudao"

    if not tenant_id and not is_real_or_production(config, auth_mode):
        tenant_id = _header(headers, "x-vango-tenant")
        if tenant_id:
            source = "header"

    if not tenant_id:
        tenant_id = _clean(_cfg_get(config, "yudao", "tenant_id"))
        if tenant_id:
            source = "config"

    if not tenant_id:
        if is_real_or_production(config, auth_mode):
            raise TenantPolicyError("缺少租户上下文：real/production 模式必须提供 tenant_id")
        tenant_id = "default"
        source = "default"

    org_id = _clean(attrs.get("org_id")) or _clean(attrs.get("dept_id")) or None
    data_scope_version = _clean(attrs.get("data_scope_version")) or _clean(attrs.get("permission_version")) or None
    return TenantContext(
        tenant_id=tenant_id,
        org_id=org_id,
        data_scope_version=data_scope_version,
        source=source,
    )
