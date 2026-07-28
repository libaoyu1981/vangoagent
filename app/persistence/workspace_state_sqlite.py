"""Shared SQLite Workspace-state boundary primitives.

This module owns value normalization shared by Session and Memory.  It never
mints Workspace capabilities and does not contain domain CRUD SQL.
"""

from __future__ import annotations

import unicodedata
from typing import Literal, NamedTuple

from app.workspaces.state_scope import (
    WORKSPACE_BINDING_MISMATCH,
    WORKSPACE_BINDING_REQUIRED,
    WORKSPACE_STATE_LEGACY_AMBIGUOUS,
    WORKSPACE_STATE_LEGACY_READ_DISABLED,
    LegacyStateDomain,
    LegacyWorkspaceRead,
    LegacyWorkspaceReadSnapshot,
    WorkspaceDescriptorScope,
    WorkspaceDescriptorScopeSnapshot,
    WorkspaceStateAuthority,
    WorkspaceStateAuthoritySnapshot,
    require_legacy_workspace_read,
    require_workspace_descriptor_scope,
    require_workspace_state_authority,
    workspace_state_error,
)

StateOperation = Literal["read", "write", "descriptor"]
StateAccessMode = Literal[
    "authority",
    "descriptor",
    "legacy_read",
    "enterprise_v1",
]
BuildEdition = Literal["community", "enterprise", "unknown"]


class StateAccessSnapshot(NamedTuple):
    """One mutually exclusive, immutable Repository access observation."""

    mode: StateAccessMode
    authority: WorkspaceStateAuthoritySnapshot | None
    descriptor: WorkspaceDescriptorScopeSnapshot | None
    legacy: LegacyWorkspaceReadSnapshot | None


def _canonical_selector(value: object, field_name: str, *, maximum: int) -> str:
    if type(value) is not str:
        raise ValueError(f"{field_name} must be canonical text")
    normalized = unicodedata.normalize("NFC", value)
    if (
        not normalized
        or normalized != normalized.strip()
        or len(normalized) > maximum
        or any(unicodedata.category(char) in {"Cc", "Cs"} for char in normalized)
    ):
        raise ValueError(f"{field_name} must be canonical text")
    return normalized


def _raise(code: str) -> None:
    raise workspace_state_error(code)


def normalize_state_access(
    *,
    operation: StateOperation,
    require_workspace_binding: bool,
    build_edition: BuildEdition,
    authority: WorkspaceStateAuthority | None = None,
    descriptor_scope: WorkspaceDescriptorScope | None = None,
    legacy_read: LegacyWorkspaceRead | None = None,
    legacy_domain: LegacyStateDomain | str | None = None,
    tenant_id: str = "default",
    legacy_installation_scope_id: str | None = None,
    legacy_workspace_id: str | None = None,
    legacy_project_id: str | None = None,
) -> StateAccessSnapshot:
    """Normalize one public Repository permission row without opening SQLite."""

    if type(operation) is not str or operation not in {
        "read",
        "write",
        "descriptor",
    }:
        raise ValueError("workspace state operation is not supported")
    if type(require_workspace_binding) is not bool:
        raise TypeError("require_workspace_binding must be a bool")
    if type(build_edition) is not str or build_edition not in {
        "community",
        "enterprise",
        "unknown",
    }:
        raise ValueError("workspace state build edition is not supported")

    tenant = _canonical_selector(tenant_id, "tenant_id", maximum=256)
    proof_count = sum(
        proof is not None
        for proof in (authority, descriptor_scope, legacy_read)
    )
    legacy_selectors_present = any(
        value is not None
        for value in (
            legacy_domain,
            legacy_installation_scope_id,
            legacy_workspace_id,
            legacy_project_id,
        )
    )

    if proof_count > 1:
        _raise(WORKSPACE_BINDING_MISMATCH)

    if descriptor_scope is not None:
        if operation != "descriptor" or legacy_selectors_present:
            _raise(WORKSPACE_BINDING_MISMATCH)
        snapshot = require_workspace_descriptor_scope(
            descriptor_scope,
            tenant_id=tenant,
        )
        return StateAccessSnapshot("descriptor", None, snapshot, None)

    if operation == "descriptor":
        if authority is not None or legacy_read is not None or legacy_selectors_present:
            _raise(WORKSPACE_BINDING_MISMATCH)
        _raise(WORKSPACE_BINDING_REQUIRED)

    if authority is not None:
        if legacy_selectors_present:
            _raise(WORKSPACE_BINDING_MISMATCH)
        snapshot = require_workspace_state_authority(
            authority,
            require_enabled=True,
        )
        if snapshot.tenant_id != tenant:
            _raise(WORKSPACE_BINDING_MISMATCH)
        return StateAccessSnapshot("authority", snapshot, None, None)

    if legacy_read is not None:
        if operation != "read" or build_edition != "community":
            _raise(WORKSPACE_STATE_LEGACY_READ_DISABLED)
        try:
            installation = _canonical_selector(
                legacy_installation_scope_id,
                "legacy_installation_scope_id",
                maximum=256,
            )
            workspace = _canonical_selector(
                legacy_workspace_id,
                "legacy_workspace_id",
                maximum=256,
            )
            project = _canonical_selector(
                legacy_project_id,
                "legacy_project_id",
                maximum=64,
            )
        except ValueError:
            _raise(WORKSPACE_STATE_LEGACY_AMBIGUOUS)
        if legacy_domain is None:
            _raise(WORKSPACE_STATE_LEGACY_AMBIGUOUS)
        snapshot = require_legacy_workspace_read(
            legacy_read,
            domain=legacy_domain,
            installation_scope_id=installation,
            tenant_id=tenant,
            workspace_id=workspace,
            project_id=project,
            row_workspace_id=None,
        )
        return StateAccessSnapshot("legacy_read", None, None, snapshot)

    if legacy_selectors_present:
        _raise(WORKSPACE_BINDING_MISMATCH)
    if require_workspace_binding or build_edition != "enterprise":
        _raise(WORKSPACE_BINDING_REQUIRED)
    return StateAccessSnapshot("enterprise_v1", None, None, None)
