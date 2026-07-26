"""Canonical CPv2 identity contract helpers.

This module is deliberately independent from ``app.gateway.main``.  It provides
the P10 identity shape and fail-closed conversion rules that later endpoint
adapters can consume before any repository or payload read.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any


class IdentityContractError(ValueError):
    """Typed fail-closed identity contract error."""

    def __init__(self, code: str, detail: str, *, status_code: int = 403):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status_code = status_code


class DeploymentMode(StrEnum):
    SINGLE_TENANT_LOCAL = "single_tenant_local"
    MULTI_TENANT = "multi_tenant"
    PORTFOLIO = "portfolio"
    PRODUCTION = "production"


class SubjectType(StrEnum):
    HUMAN = "human"
    SERVICE_ACCOUNT = "service_account"
    WORKLOAD_IDENTITY = "workload_identity"
    BREAK_GLASS = "break_glass"


class CredentialType(StrEnum):
    BEARER_TOKEN = "bearer_token"
    SESSION_COOKIE = "session_cookie"
    SERVICE_TOKEN = "service_token"
    WORKLOAD_ASSERTION = "workload_assertion"
    BREAK_GLASS_TOKEN = "break_glass_token"


class TenantSource(StrEnum):
    CLAIM = "claim"
    MEMBERSHIP = "membership"
    CONFIG = "config"
    LEGACY_HEADER = "legacy_header"
    LEGACY_DEFAULT = "legacy_default"
    AUTOMATION = "automation"
    IM = "im"
    SNAPSHOT = "snapshot"


@dataclass(frozen=True, slots=True)
class CapabilityGrant:
    code: str
    version: str
    source: str = "membership"

    def __post_init__(self) -> None:
        if not self.code or self.code == "*":
            raise IdentityContractError("INVALID_CAPABILITY", "capability code must be stable and non-wildcard")
        if not self.version:
            raise IdentityContractError("CAPABILITY_VERSION_REQUIRED", "capability version is required")


@dataclass(frozen=True, slots=True)
class TenantMembership:
    tenant_id: str
    source: TenantSource
    version: str
    roles: tuple[str, ...] = ()
    capabilities: tuple[CapabilityGrant, ...] = ()
    valid_from: datetime | None = None
    valid_until: datetime | None = None


@dataclass(frozen=True, slots=True)
class ProjectMembership:
    tenant_id: str
    project_id: str
    version: str
    role_bundles: tuple[str, ...] = ()
    capabilities: tuple[CapabilityGrant, ...] = ()
    owner: bool = False
    environment_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ImpersonationStep:
    actor_subject_id: str
    reason: str
    ticket: str
    authn_assurance: str
    issued_at: datetime


@dataclass(frozen=True, slots=True)
class IdentityContext:
    subject_id: str
    subject_type: SubjectType
    tenant_memberships: tuple[TenantMembership, ...]
    project_memberships: tuple[ProjectMembership, ...]
    role_capability_version: str
    credential_type: CredentialType
    credential_id: str
    authn_assurance: str
    session_id: str
    issued_at: datetime
    expires_at: datetime
    impersonation_chain: tuple[ImpersonationStep, ...] = ()
    subject_display: str | None = None
    metadata: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.subject_id:
            raise IdentityContractError("SUBJECT_REQUIRED", "subject_id is required")
        if not self.tenant_memberships:
            raise IdentityContractError("TENANT_MEMBERSHIP_REQUIRED", "tenant membership is required")
        if not self.role_capability_version:
            raise IdentityContractError("CAPABILITY_VERSION_REQUIRED", "role/capability version is required")
        if not self.authn_assurance:
            raise IdentityContractError("AUTHN_ASSURANCE_REQUIRED", "authn assurance is required")
        if not self.session_id:
            raise IdentityContractError("SESSION_REQUIRED", "session_id is required")
        if self.expires_at <= self.issued_at:
            raise IdentityContractError("IDENTITY_EXPIRY_INVALID", "expires_at must be after issued_at")

    @property
    def tenant_ids(self) -> frozenset[str]:
        return frozenset(item.tenant_id for item in self.tenant_memberships)

    @property
    def project_keys(self) -> frozenset[tuple[str, str]]:
        return frozenset((item.tenant_id, item.project_id) for item in self.project_memberships)

    def assert_not_expired(self, now: datetime | None = None) -> None:
        now = now or datetime.now(UTC)
        if self.expires_at <= now:
            raise IdentityContractError("IDENTITY_EXPIRED", "identity context is expired", status_code=401)

    def tenant_membership(self, tenant_id: str) -> TenantMembership | None:
        return next((item for item in self.tenant_memberships if item.tenant_id == tenant_id), None)

    def project_membership(self, tenant_id: str, project_id: str) -> ProjectMembership | None:
        return next(
            (
                item
                for item in self.project_memberships
                if item.tenant_id == tenant_id and item.project_id == project_id
            ),
            None,
        )

    def capability_codes(self, *, tenant_id: str | None = None, project_id: str | None = None) -> frozenset[str]:
        grants: list[CapabilityGrant] = []
        if tenant_id is not None:
            tenant = self.tenant_membership(tenant_id)
            if tenant:
                grants.extend(tenant.capabilities)
        if tenant_id is not None and project_id is not None:
            project = self.project_membership(tenant_id, project_id)
            if project:
                grants.extend(project.capabilities)
        return frozenset(grant.code for grant in grants)

    def to_audit_public(self) -> dict[str, Any]:
        """Return audit-safe identity metadata without token/credential secrets."""

        return {
            "subject_id": self.subject_id,
            "subject_type": self.subject_type.value,
            "credential_type": self.credential_type.value,
            "credential_id": self.credential_id,
            "authn_assurance": self.authn_assurance,
            "session_id": self.session_id,
            "role_capability_version": self.role_capability_version,
            "tenant_ids": sorted(self.tenant_ids),
            "project_keys": sorted(f"{tenant}/{project}" for tenant, project in self.project_keys),
            "impersonation_chain": [
                {
                    "actor_subject_id": step.actor_subject_id,
                    "reason": step.reason,
                    "ticket": step.ticket,
                    "authn_assurance": step.authn_assurance,
                    "issued_at": step.issued_at.isoformat(),
                }
                for step in self.impersonation_chain
            ],
        }


def _as_utc(value: datetime | None, fallback: datetime) -> datetime:
    value = value or fallback
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _split_project_from_permission(code: str) -> str | None:
    parts = code.split(":")
    if len(parts) >= 3 and parts[0] == "agent" and parts[1] != "system":
        return parts[1]
    return None


def _capability_version(attrs: dict[str, Any], deployment_mode: DeploymentMode) -> str:
    version = (
        attrs.get("capability_version")
        or attrs.get("permission_version")
        or attrs.get("data_scope_version")
        or attrs.get("membership_version")
    )
    if version:
        return str(version)
    if deployment_mode == DeploymentMode.SINGLE_TENANT_LOCAL:
        return "legacy-local-v1"
    raise IdentityContractError("CAPABILITY_VERSION_REQUIRED", "multi-tenant identity requires capability version")


def build_identity_context_from_legacy_identity(
    legacy_identity: Any,
    *,
    deployment_mode: DeploymentMode,
    configured_tenant_id: str | None = None,
    session_id: str = "legacy-session",
    credential_type: CredentialType = CredentialType.BEARER_TOKEN,
    credential_id: str = "legacy-credential",
    authn_assurance: str = "aal1",
    issued_at: datetime | None = None,
    expires_at: datetime | None = None,
) -> IdentityContext:
    """Convert the existing harness Identity into a canonical fail-closed context.

    The conversion intentionally accepts config tenant fallback only for the
    explicit local single-tenant deployment mode.  Multi-tenant and production
    modes must supply a trusted claim/membership tenant and a capability version.
    """

    attrs = dict(getattr(legacy_identity, "attrs", None) or {})
    subject_id = str(getattr(legacy_identity, "user_id", "") or "")
    roles = tuple(str(role) for role in (getattr(legacy_identity, "roles", None) or ()))
    raw_permissions = tuple(str(code) for code in (getattr(legacy_identity, "permissions", None) or ()))
    tenant_id = str(attrs.get("tenant_id") or "").strip()
    tenant_source = str(attrs.get("tenant_source") or TenantSource.CLAIM.value).strip()

    if not tenant_id and deployment_mode == DeploymentMode.SINGLE_TENANT_LOCAL and configured_tenant_id:
        tenant_id = configured_tenant_id
        tenant_source = TenantSource.CONFIG.value
    if not tenant_id:
        raise IdentityContractError("TENANT_CLAIM_REQUIRED", "trusted tenant claim or membership is required")
    if deployment_mode != DeploymentMode.SINGLE_TENANT_LOCAL and tenant_source in {
        TenantSource.CONFIG.value,
        TenantSource.LEGACY_DEFAULT.value,
        "default",
        "header",
        TenantSource.LEGACY_HEADER.value,
    }:
        raise IdentityContractError(
            "CONFIG_TENANT_FALLBACK_FORBIDDEN",
            "config/header/default tenant fallback is forbidden outside explicit single-tenant deployment",
        )
    if deployment_mode != DeploymentMode.SINGLE_TENANT_LOCAL and "*" in raw_permissions:
        raise IdentityContractError("WILDCARD_HUMAN_FORBIDDEN", "wildcard human permissions are forbidden")

    capability_version = _capability_version(attrs, deployment_mode)
    grants = tuple(CapabilityGrant(code=code, version=capability_version) for code in raw_permissions if code != "*")
    tenant = TenantMembership(
        tenant_id=tenant_id,
        source=TenantSource(tenant_source) if tenant_source in TenantSource._value2member_map_ else TenantSource.CLAIM,
        version=str(attrs.get("membership_version") or capability_version),
        roles=roles,
        capabilities=grants,
    )
    project_ids = sorted({project for code in raw_permissions if (project := _split_project_from_permission(code))})
    project_memberships = tuple(
        ProjectMembership(
            tenant_id=tenant_id,
            project_id=project_id,
            version=str(attrs.get("membership_version") or capability_version),
            role_bundles=roles,
            capabilities=tuple(grant for grant in grants if _split_project_from_permission(grant.code) == project_id),
        )
        for project_id in project_ids
    )
    now = _as_utc(issued_at, datetime.now(UTC))
    expiry = _as_utc(expires_at, now + timedelta(days=365))
    return IdentityContext(
        subject_id=subject_id,
        subject_type=SubjectType.HUMAN,
        tenant_memberships=(tenant,),
        project_memberships=project_memberships,
        role_capability_version=capability_version,
        credential_type=credential_type,
        credential_id=credential_id,
        authn_assurance=authn_assurance,
        session_id=session_id,
        issued_at=now,
        expires_at=expiry,
    )
