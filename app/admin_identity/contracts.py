"""P28 Admin/Identity local contract proof.

This module is not wired to FastAPI routes. It models Project/member/group/role
capability bundle assignment, service account, workload identity and credential
lifecycle evidence while keeping token never displayed.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


TOKEN_DISPLAY_ALLOWED = False
CREDENTIAL_SECRET_DISPLAY_ALLOWED = False
BACKUP_SECRET_DISPLAY_ALLOWED = False
WILDCARD_HUMAN_PERMISSION_PRODUCTION_ALLOWED = False
PRODUCTION_R4_ADMIN_ACTION_ALLOWED = False

ADMIN_IDENTITY_PROOF_SCOPE = (
    "Project/member/group/role capability bundle; service account; workload identity; "
    "credential lifecycle; rotation; revoke; expiry; last-used; owner; impersonation; break-glass"
)


class AdminScopeLevel(StrEnum):
    PLATFORM = "platform"
    TENANT = "tenant"
    PROJECT = "project"


class IdentityKind(StrEnum):
    HUMAN = "human"
    SERVICE_ACCOUNT = "service_account"
    WORKLOAD_IDENTITY = "workload_identity"


@dataclass(frozen=True)
class AdminScope:
    scope_level: AdminScopeLevel
    tenant_id: str | None
    project_id: str | None
    capability: str

    def __post_init__(self) -> None:
        if self.scope_level == AdminScopeLevel.PLATFORM and not self.capability.startswith("platform."):
            raise ValueError("platform_admin_requires_platform_capability")
        if self.scope_level == AdminScopeLevel.TENANT and not self.tenant_id:
            raise ValueError("tenant_admin_requires_tenant_id")
        if self.scope_level == AdminScopeLevel.PROJECT and (not self.tenant_id or not self.project_id):
            raise ValueError("project_admin_requires_tenant_and_project")

    def public(self) -> dict[str, Any]:
        return {
            "scope_level": self.scope_level.value,
            "tenant_id": self.tenant_id,
            "project_id": self.project_id,
            "capability": self.capability,
            "allowed_actions_source": "allowed_actions",
            "production_r4_admin_action_allowed": PRODUCTION_R4_ADMIN_ACTION_ALLOWED,
        }


@dataclass(frozen=True)
class CredentialLifecycle:
    credential_type: str
    credential_id: str
    owner: str
    rotation: str
    revoke: str
    expiry: str
    last_used: str
    token: str | None = None
    credential_secret: str | None = None

    def public(self) -> dict[str, Any]:
        return {
            "credential_type": self.credential_type,
            "credential_id": self.credential_id,
            "owner": self.owner,
            "rotation": self.rotation,
            "revoke": self.revoke,
            "expiry": self.expiry,
            "last-used": self.last_used,
            "token": None,
            "credential_secret": None,
            "token never displayed": not TOKEN_DISPLAY_ALLOWED,
            "credential_secret_display_allowed": CREDENTIAL_SECRET_DISPLAY_ALLOWED,
        }


@dataclass(frozen=True)
class CapabilityBundleAssignment:
    subject_id: str
    identity_kind: IdentityKind
    bundle_id: str
    scope: AdminScope
    capability_version: str
    credential: CredentialLifecycle | None = None

    def __post_init__(self) -> None:
        if self.identity_kind == IdentityKind.HUMAN and self.bundle_id in {"*", "demo_admin"}:
            raise ValueError("wildcard_or_demo_human_permission_forbidden")

    def public(self) -> dict[str, Any]:
        return {
            "subject_id": self.subject_id,
            "identity_kind": self.identity_kind.value,
            "Project/member/group/role capability bundle": self.bundle_id,
            "scope": self.scope.public(),
            "capability_version": self.capability_version,
            "service account": self.identity_kind == IdentityKind.SERVICE_ACCOUNT,
            "workload identity": self.identity_kind == IdentityKind.WORKLOAD_IDENTITY,
            "credential_lifecycle": self.credential.public() if self.credential else None,
            "wildcard_human_permission_production_allowed": WILDCARD_HUMAN_PERMISSION_PRODUCTION_ALLOWED,
        }


@dataclass(frozen=True)
class ImpersonationSession:
    resulting_subject: str
    original_actor: str
    reason: str
    ticket: str
    ttl_seconds: int
    authn_assurance: str
    mode: str = "impersonation"

    def __post_init__(self) -> None:
        if self.mode not in {"impersonation", "break-glass"}:
            raise ValueError("unsupported_impersonation_mode")
        if not self.original_actor or not self.reason or not self.ticket:
            raise ValueError("impersonation_requires_original_actor_reason_ticket")
        if self.ttl_seconds <= 0:
            raise ValueError("impersonation_requires_positive_TTL")

    def public(self) -> dict[str, Any]:
        return {
            "resulting_subject": self.resulting_subject,
            "original actor": self.original_actor,
            "reason": self.reason,
            "ticket": self.ticket,
            "TTL": self.ttl_seconds,
            "authn_assurance": self.authn_assurance,
            "impersonation": self.mode == "impersonation",
            "break-glass": self.mode == "break-glass",
            "original_actor_preserved_in_audit": True,
        }


assert TOKEN_DISPLAY_ALLOWED is False
assert CREDENTIAL_SECRET_DISPLAY_ALLOWED is False
assert BACKUP_SECRET_DISPLAY_ALLOWED is False
assert WILDCARD_HUMAN_PERMISSION_PRODUCTION_ALLOWED is False
assert PRODUCTION_R4_ADMIN_ACTION_ALLOWED is False
