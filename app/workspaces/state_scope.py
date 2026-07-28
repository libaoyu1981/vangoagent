"""Trusted Workspace scope contracts shared by core-state repositories.

This module deliberately contains only process-local authority, canonical
serialization, and fail-closed validation primitives.  It does not read
request data, environment variables, configuration files, or persistence
backends.  Workspace Control and repository factories are the only production
callers that should mint the private trusted capability types below.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import threading
import unicodedata
import weakref
from dataclasses import dataclass
from datetime import UTC, datetime, timezone
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Literal, NamedTuple, TypeVar

from app.edition.build import PRODUCT_EDITION
from app.workspaces.contracts import COMMUNITY_PROFILE_KEYS
from vango_harness.context import (
    WorkspaceRunBinding,
    WorkspaceRunScopeSnapshot,
    _trusted_workspace_run_binding,
    _validated_workspace_run_scope,
)


WORKSPACE_BINDING_REQUIRED = "WORKSPACE_BINDING_REQUIRED"
WORKSPACE_BINDING_UNTRUSTED = "WORKSPACE_BINDING_UNTRUSTED"
WORKSPACE_BINDING_MISMATCH = "WORKSPACE_BINDING_MISMATCH"
WORKSPACE_STATE_PARENT_MISMATCH = "WORKSPACE_STATE_PARENT_MISMATCH"
WORKSPACE_STATE_NOT_FOUND = "WORKSPACE_STATE_NOT_FOUND"
WORKSPACE_STATE_LEGACY_READ_DISABLED = "WORKSPACE_STATE_LEGACY_READ_DISABLED"
WORKSPACE_STATE_LEGACY_AMBIGUOUS = "WORKSPACE_STATE_LEGACY_AMBIGUOUS"
WORKSPACE_STATE_LEGACY_UNIQUE_CONFLICT = "WORKSPACE_STATE_LEGACY_UNIQUE_CONFLICT"
WORKSPACE_STATE_SCHEMA_NOT_EXPANDED = "WORKSPACE_STATE_SCHEMA_NOT_EXPANDED"
WORKSPACE_STATE_MULTI_WORKSPACE_DISABLED = "WORKSPACE_STATE_MULTI_WORKSPACE_DISABLED"
WORKSPACE_STATE_BACKEND_DRIFT = "WORKSPACE_STATE_BACKEND_DRIFT"
WORKSPACE_STATE_DATABASE_PATH_CONFLICT = "WORKSPACE_STATE_DATABASE_PATH_CONFLICT"
WORKSPACE_STATE_INTEGRITY_ERROR = "WORKSPACE_STATE_INTEGRITY_ERROR"
WORKSPACE_STATE_AGENT_DISABLED = "WORKSPACE_STATE_AGENT_DISABLED"
WORKSPACE_STATE_RECOVERY_STALE = "WORKSPACE_STATE_RECOVERY_STALE"

WORKSPACE_STATE_ERROR_CODES = frozenset(
    {
        WORKSPACE_BINDING_REQUIRED,
        WORKSPACE_BINDING_UNTRUSTED,
        WORKSPACE_BINDING_MISMATCH,
        WORKSPACE_STATE_PARENT_MISMATCH,
        WORKSPACE_STATE_NOT_FOUND,
        WORKSPACE_STATE_LEGACY_READ_DISABLED,
        WORKSPACE_STATE_LEGACY_AMBIGUOUS,
        WORKSPACE_STATE_LEGACY_UNIQUE_CONFLICT,
        WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
        WORKSPACE_STATE_MULTI_WORKSPACE_DISABLED,
        WORKSPACE_STATE_BACKEND_DRIFT,
        WORKSPACE_STATE_DATABASE_PATH_CONFLICT,
        WORKSPACE_STATE_INTEGRITY_ERROR,
        WORKSPACE_STATE_AGENT_DISABLED,
        WORKSPACE_STATE_RECOVERY_STALE,
    }
)

_WORKSPACE_STATE_ERROR_SPECS = MappingProxyType(
    {
        WORKSPACE_BINDING_REQUIRED: (
            "A trusted Workspace binding is required",
            False,
        ),
        WORKSPACE_BINDING_UNTRUSTED: (
            "Workspace authority is unavailable",
            False,
        ),
        WORKSPACE_BINDING_MISMATCH: (
            "Workspace scope does not match",
            False,
        ),
        WORKSPACE_STATE_PARENT_MISMATCH: (
            "Workspace parent state does not match",
            False,
        ),
        WORKSPACE_STATE_NOT_FOUND: (
            "Workspace state was not found",
            False,
        ),
        WORKSPACE_STATE_LEGACY_READ_DISABLED: (
            "Legacy Workspace state read is unavailable",
            False,
        ),
        WORKSPACE_STATE_LEGACY_AMBIGUOUS: (
            "Legacy Workspace state cannot be mapped unambiguously",
            False,
        ),
        WORKSPACE_STATE_LEGACY_UNIQUE_CONFLICT: (
            "Legacy Workspace state conflicts with scoped state",
            False,
        ),
        WORKSPACE_STATE_SCHEMA_NOT_EXPANDED: (
            "Workspace state schema is unavailable",
            True,
        ),
        WORKSPACE_STATE_MULTI_WORKSPACE_DISABLED: (
            "Multiple Workspaces are unavailable",
            False,
        ),
        WORKSPACE_STATE_BACKEND_DRIFT: (
            "Workspace state backends are not consistent",
            False,
        ),
        WORKSPACE_STATE_DATABASE_PATH_CONFLICT: (
            "Workspace state database paths conflict",
            False,
        ),
        WORKSPACE_STATE_INTEGRITY_ERROR: (
            "Workspace state integrity validation failed",
            False,
        ),
        WORKSPACE_STATE_AGENT_DISABLED: (
            "Workspace Agent is not enabled",
            False,
        ),
        WORKSPACE_STATE_RECOVERY_STALE: (
            "Workspace state recovery proof is stale",
            False,
        ),
    }
)

BINDING_DIGEST_VERSION_V2 = "workspace-binding-v2"
BINDING_NAMESPACE_VERSION_V2 = "workspace-state-v2"
RUN_EVENT_HASH_VERSION_V2 = "workspace-run-event-v2"

RUN_EVENT_V2_CANONICAL_FIELDS = (
    "event_id",
    "installation_scope_id",
    "tenant_id",
    "workspace_id",
    "run_id",
    "seq",
    "trace_id",
    "request_id",
    "thread_id",
    "user_id",
    "project",
    "profile_key",
    "agent_instance_id",
    "event_type",
    "payload_json",
    "created_at",
    "hash_version",
)

_RUN_EVENT_V2_OPTIONAL_FIELDS = frozenset(
    {"trace_id", "request_id", "thread_id", "user_id"}
)
_RUN_EVENT_V2_REQUIRED_FIELDS = frozenset(RUN_EVENT_V2_CANONICAL_FIELDS).difference(
    _RUN_EVENT_V2_OPTIONAL_FIELDS,
    {"hash_version"},
)
_CANONICAL_KEY_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_HEX_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
_MAX_STATE_INTEGER = (1 << 63) - 1
_RUN_EVENT_MAX_PAYLOAD_UTF8_BYTES = 1_048_576
_RUN_EVENT_MAX_JSON_DEPTH = 64
_RUN_EVENT_MAX_JSON_NODES = 10_000
_WORKSPACE_STATE_ERROR_FALLBACK = WORKSPACE_STATE_INTEGRITY_ERROR
_WORKSPACE_STATE_ERROR_LOCKED_ATTRIBUTES = frozenset(
    {"code", "message", "retryable", "args"}
)


@dataclass(frozen=True, slots=True, repr=False)
class _WorkspaceStateErrorRecord:
    reference: weakref.ReferenceType[Any]
    code: str
    registration_nonce: bytes
    seal: bytes

    def __repr__(self) -> str:
        return "WorkspaceStateErrorRecord(<redacted>)"


def _build_workspace_state_error_identity_registry() -> tuple[Any, Any]:
    # Error weakref callbacks can run synchronously while resolve is sealing.
    # Reentrancy prevents same-thread GC cleanup from self-deadlocking.
    lock = threading.RLock()
    records: dict[int, _WorkspaceStateErrorRecord] = {}
    anchors: dict[int, tuple[object, ...]] = {}
    seal_key = secrets.token_bytes(hashlib.sha256().digest_size)
    registry_nonce = secrets.token_bytes(hashlib.sha256().digest_size)
    record_tag = b"workspace-state-error-record-v1"
    anchor_tag = b"workspace-state-error-anchor-v1"

    def frame(part: bytes) -> bytes:
        if type(part) is not bytes:
            raise ValueError("workspace state error record is invalid")
        return len(part).to_bytes(8, "big", signed=False) + part

    def integer_bytes(value: int) -> bytes:
        if type(value) is not int or value < 0:
            raise ValueError("workspace state error record is invalid")
        size = max(1, (value.bit_length() + 7) // 8)
        return value.to_bytes(size, "big", signed=False)

    def seal_record(
        *,
        object_id: int,
        reference: weakref.ReferenceType[Any],
        code: str,
        registration_nonce: bytes,
    ) -> bytes:
        if (
            type(reference) is not weakref.ReferenceType
            or type(code) is not str
            or code not in _WORKSPACE_STATE_ERROR_SPECS
            or type(registration_nonce) is not bytes
            or len(registration_nonce) != hashlib.sha256().digest_size
        ):
            raise ValueError("workspace state error record is invalid")
        body = b"".join(
            frame(part)
            for part in (
                record_tag,
                registry_nonce,
                integer_bytes(object_id),
                integer_bytes(id(reference)),
                code.encode("ascii"),
                registration_nonce,
            )
        )
        return hmac.new(seal_key, body, hashlib.sha256).digest()

    def make_anchor(
        *,
        object_id: int,
        record_id: int,
        reference_id: int,
        code_bytes: bytes,
        registration_nonce: bytes,
        record_seal: bytes,
    ) -> tuple[object, ...]:
        anchor_body = b"".join(
            frame(part)
            for part in (
                anchor_tag,
                registry_nonce,
                integer_bytes(object_id),
                integer_bytes(record_id),
                integer_bytes(reference_id),
                code_bytes,
                registration_nonce,
                record_seal,
            )
        )
        anchor_seal = hmac.new(
            seal_key,
            anchor_body,
            hashlib.sha256,
        ).digest()
        return (
            anchor_tag,
            object_id,
            record_id,
            reference_id,
            code_bytes,
            registration_nonce,
            record_seal,
            anchor_seal,
        )

    def pair_is_valid(error: object) -> str | None:
        if type(error) is not WorkspaceStateError:
            return None
        object_id = id(error)
        record = records.get(object_id)
        anchor = anchors.get(object_id)
        if type(record) is not _WorkspaceStateErrorRecord:
            return None
        try:
            record_reference = record.reference
            record_code = record.code
            record_registration_nonce = record.registration_nonce
            record_seal = record.seal
        except (AttributeError, RuntimeError, TypeError):
            return None
        if (
            type(record_reference) is not weakref.ReferenceType
            or record_reference() is not error
            or type(record_code) is not str
            or record_code not in _WORKSPACE_STATE_ERROR_SPECS
            or type(record_registration_nonce) is not bytes
            or len(record_registration_nonce) != hashlib.sha256().digest_size
            or type(record_seal) is not bytes
            or len(record_seal) != hashlib.sha256().digest_size
            or type(anchor) is not tuple
            or len(anchor) != 8
            or type(anchor[0]) is not bytes
            or type(anchor[1]) is not int
            or type(anchor[2]) is not int
            or type(anchor[3]) is not int
            or type(anchor[4]) is not bytes
            or type(anchor[5]) is not bytes
            or type(anchor[6]) is not bytes
            or type(anchor[7]) is not bytes
        ):
            return None
        try:
            expected_record_seal = seal_record(
                object_id=object_id,
                reference=record_reference,
                code=record_code,
                registration_nonce=record_registration_nonce,
            )
            expected_anchor = make_anchor(
                object_id=object_id,
                record_id=id(record),
                reference_id=id(record_reference),
                code_bytes=record_code.encode("ascii"),
                registration_nonce=record_registration_nonce,
                record_seal=record_seal,
            )
        except (AttributeError, TypeError, ValueError, UnicodeError):
            return None
        if (
            hmac.compare_digest(record_seal, expected_record_seal)
            and anchor[:-1] == expected_anchor[:-1]
            and type(anchor[-1]) is bytes
            and hmac.compare_digest(anchor[-1], expected_anchor[-1])
        ):
            return record_code
        return None

    def register(error: WorkspaceStateError, *, code: str) -> None:
        if (
            type(error) is not WorkspaceStateError
            or type(code) is not str
            or code not in _WORKSPACE_STATE_ERROR_SPECS
        ):
            raise ValueError("workspace state error registration is invalid")
        object_id = id(error)

        def discard(
            reference: weakref.ReferenceType[Any],
            *,
            registered_object_id: int = object_id,
        ) -> None:
            with lock:
                anchor = anchors.get(registered_object_id)
                if (
                    type(anchor) is tuple
                    and len(anchor) == 8
                    and type(anchor[3]) is int
                    and anchor[3] == id(reference)
                ):
                    records.pop(registered_object_id, None)
                    anchors.pop(registered_object_id, None)

        reference = weakref.ref(error, discard)
        registration_nonce = secrets.token_bytes(hashlib.sha256().digest_size)
        seal = seal_record(
            object_id=object_id,
            reference=reference,
            code=code,
            registration_nonce=registration_nonce,
        )
        record = _WorkspaceStateErrorRecord(
            reference=reference,
            code=code,
            registration_nonce=registration_nonce,
            seal=seal,
        )
        anchor = make_anchor(
            object_id=object_id,
            record_id=id(record),
            reference_id=id(reference),
            code_bytes=code.encode("ascii"),
            registration_nonce=registration_nonce,
            record_seal=seal,
        )
        with lock:
            if object_id in records or object_id in anchors:
                raise ValueError("workspace state error identity is already registered")
            records[object_id] = record
            anchors[object_id] = anchor

    def resolve(error: object) -> str:
        with lock:
            code = pair_is_valid(error)
            if code is not None:
                return code
            object_id = id(error)
            record = records.get(object_id)
            anchors.pop(object_id, None)
            if records.get(object_id) is record:
                records.pop(object_id, None)
        return _WORKSPACE_STATE_ERROR_FALLBACK

    return register, resolve


(
    _register_workspace_state_error,
    _resolve_workspace_state_error,
) = _build_workspace_state_error_identity_registry()


class WorkspaceStateError(RuntimeError):
    """Stable, registry-backed failure raised by the Workspace state boundary."""

    def __init_subclass__(cls, **kwargs: object) -> None:
        del cls, kwargs
        raise TypeError("WorkspaceStateError cannot be subclassed")

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
    ) -> None:
        if (
            type(self) is not WorkspaceStateError
            or type(code) is not str
            or type(message) is not str
            or type(retryable) is not bool
        ):
            raise ValueError("workspace state error triple is not registered")
        registered = _WORKSPACE_STATE_ERROR_SPECS.get(code)
        if registered is None:
            raise ValueError("workspace state error triple is not registered")
        registered_message, registered_retryable = registered
        try:
            exact_message = hmac.compare_digest(
                message.encode("utf-8", errors="strict"),
                registered_message.encode("utf-8", errors="strict"),
            )
        except UnicodeEncodeError:
            exact_message = False
        if not exact_message or retryable is not registered_retryable:
            raise ValueError("workspace state error triple is not registered")
        _register_workspace_state_error(self, code=code)
        super().__init__(registered_message)

    @property
    def code(self) -> str:
        return _resolve_workspace_state_error(self)

    @property
    def message(self) -> str:
        code = _resolve_workspace_state_error(self)
        return _WORKSPACE_STATE_ERROR_SPECS[code][0]

    @property
    def retryable(self) -> bool:
        code = _resolve_workspace_state_error(self)
        return _WORKSPACE_STATE_ERROR_SPECS[code][1]

    def __setattr__(self, name: str, value: Any) -> None:
        if name in _WORKSPACE_STATE_ERROR_LOCKED_ATTRIBUTES:
            raise AttributeError("workspace state errors are immutable")
        super().__setattr__(name, value)

    def __str__(self) -> str:
        code = _resolve_workspace_state_error(self)
        return _WORKSPACE_STATE_ERROR_SPECS[code][0]

    def to_public_dict(self) -> dict[str, Any]:
        """Return a stable response without scope values or backend details."""

        code = _resolve_workspace_state_error(self)
        message, retryable = _WORKSPACE_STATE_ERROR_SPECS[code]
        return {
            "code": code,
            "message": message,
            "retryable": retryable,
        }

    def __repr__(self) -> str:
        code = _resolve_workspace_state_error(self)
        return f"WorkspaceStateError(code={code!r})"


def _state_error(code: str) -> WorkspaceStateError:
    message, retryable = _WORKSPACE_STATE_ERROR_SPECS[code]
    return WorkspaceStateError(code, message, retryable=retryable)


def workspace_state_error(code: str) -> WorkspaceStateError:
    """Return one registry-backed error from the frozen public code set."""

    if type(code) is not str or code not in WORKSPACE_STATE_ERROR_CODES:
        raise ValueError("workspace state error code is not registered")
    return _state_error(code)


def workspace_state_build_edition() -> Literal[
    "community",
    "enterprise",
    "unknown",
]:
    """Return the exact source build descriptor without runtime overrides."""

    descriptor = PRODUCT_EDITION
    if type(descriptor) is not str:
        return "unknown"
    try:
        encoded = descriptor.encode("ascii", errors="strict")
    except UnicodeEncodeError:
        return "unknown"
    if hmac.compare_digest(encoded, b"community"):
        return "community"
    if hmac.compare_digest(encoded, b"enterprise"):
        return "enterprise"
    return "unknown"


def _is_exact_enterprise_build() -> bool:
    return workspace_state_build_edition() == "enterprise"


def validate_workspace_state_binding_mode(
    require_workspace_binding: bool | None = None,
) -> bool:
    """Resolve the immutable build-time Repository binding mode.

    Only the exact source descriptor ``enterprise`` may retain the unbound v1
    compatibility path.  Community, unknown, malformed, and monkeyed runtime
    configuration all fail closed because this function never reads runtime
    configuration or environment variables.
    """

    if (
        require_workspace_binding is not None
        and type(require_workspace_binding) is not bool
    ):
        raise TypeError("require_workspace_binding must be a bool or None")
    enterprise_build = _is_exact_enterprise_build()
    if require_workspace_binding is None:
        return not enterprise_build
    if not require_workspace_binding and not enterprise_build:
        raise _state_error(WORKSPACE_BINDING_REQUIRED)
    return require_workspace_binding


def workspace_state_mode(
    require_workspace_binding: bool | None = None,
) -> Literal["strict", "enterprise_legacy"]:
    """Return the readiness-safe name of the locked Repository mode."""

    if validate_workspace_state_binding_mode(require_workspace_binding):
        return "strict"
    return "enterprise_legacy"


def _normalize_unicode_scalar_text(value: object) -> str:
    if type(value) is not str:
        raise TypeError("value must be a string")
    try:
        value.encode("utf-8", errors="strict")
        return value
    except UnicodeEncodeError:
        try:
            normalized = value.encode(
                "utf-16-le",
                errors="surrogatepass",
            ).decode("utf-16-le", errors="strict")
            normalized.encode("utf-8", errors="strict")
            return normalized
        except UnicodeError as exc:
            raise ValueError("value is not Unicode scalar text") from exc


def _canonical_text(
    value: object,
    field_name: str,
    *,
    maximum: int = 256,
    key: bool = False,
) -> str:
    if type(value) is not str:
        raise TypeError(f"{field_name} must be a string")
    value = _normalize_unicode_scalar_text(value)
    if not value or value != value.strip():
        raise ValueError(f"{field_name} must be non-empty canonical text")
    if len(value) > maximum:
        raise ValueError(f"{field_name} exceeds its maximum length")
    if any(unicodedata.category(char).startswith("C") for char in value):
        raise ValueError(f"{field_name} must not contain control characters")
    if key and not _CANONICAL_KEY_RE.fullmatch(value):
        raise ValueError(f"{field_name} is not a canonical key")
    return value


def _positive_version(value: object, field_name: str) -> int:
    if type(value) is not int:
        raise TypeError(f"{field_name} must be an integer")
    if value < 1:
        raise ValueError(f"{field_name} must be positive")
    if value > _MAX_STATE_INTEGER:
        raise ValueError(f"{field_name} exceeds its maximum value")
    return value


@dataclass(frozen=True, slots=True, weakref_slot=True, repr=False)
class WorkspaceStateAuthority:
    """Workspace Control's stable, enabled Agent snapshot capability."""

    binding: WorkspaceRunBinding
    workspace_version: int
    agent_instance_version: int
    agent_enabled: bool

    def __post_init__(self) -> None:
        if type(self.binding) is not WorkspaceRunBinding:
            raise TypeError("binding must be a WorkspaceRunBinding")
        _positive_version(self.workspace_version, "workspace_version")
        _positive_version(
            self.agent_instance_version,
            "agent_instance_version",
        )
        if type(self.agent_enabled) is not bool:
            raise TypeError("agent_enabled must be a bool")

    @property
    def runtime_trusted(self) -> bool:
        """Return identity/PID trust; no serialized field can set this."""

        return _validated_authority_capture(self) is not None

    def __repr__(self) -> str:
        return "WorkspaceStateAuthority(<redacted>)"


@dataclass(frozen=True, slots=True, weakref_slot=True, repr=False)
class WorkspaceDescriptorScope:
    """Payload-free item descriptor lookup capability."""

    installation_scope_id: str
    tenant_id: str
    workspace_id: str

    def __post_init__(self) -> None:
        for field_name in (
            "installation_scope_id",
            "tenant_id",
            "workspace_id",
        ):
            value = _canonical_text(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, value)

    @property
    def runtime_trusted(self) -> bool:
        """Return identity/PID trust; it is never part of serialized state."""

        return _validated_descriptor_capture(self) is not None

    @property
    def content_read_allowed(self) -> Literal[False]:
        return False

    @property
    def mutation_allowed(self) -> Literal[False]:
        return False

    def __repr__(self) -> str:
        return "WorkspaceDescriptorScope(<redacted>)"


class LegacyStateDomain(StrEnum):
    """Core-state domains allowed to resolve legacy null-Workspace rows."""

    SESSION = "session"
    MEMORY = "memory"
    RUN_EVENT = "run_event"
    APPROVAL = "approval"


_LEGACY_DOMAIN_BY_VALUE = {member.value: member for member in LegacyStateDomain}


def _normalize_legacy_domain(
    value: object,
) -> LegacyStateDomain | None:
    if type(value) is LegacyStateDomain:
        return value
    if type(value) is str:
        return _LEGACY_DOMAIN_BY_VALUE.get(value)
    return None


@dataclass(frozen=True, slots=True, weakref_slot=True, repr=False)
class LegacyWorkspaceRead:
    """Read-only capability for one resolved legacy null-row bucket."""

    domain: LegacyStateDomain
    installation_scope_id: str
    tenant_id: str
    workspace_id: str
    project_id: str

    def __post_init__(self) -> None:
        domain = _normalize_legacy_domain(self.domain)
        if domain is None:
            raise ValueError("legacy Workspace state domain is not supported")
        object.__setattr__(self, "domain", domain)
        for field_name in (
            "installation_scope_id",
            "tenant_id",
            "workspace_id",
        ):
            value = _canonical_text(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, value)
        project_id = _canonical_text(
            self.project_id,
            "project_id",
            maximum=64,
            key=True,
        )
        if project_id not in COMMUNITY_PROFILE_KEYS:
            raise ValueError("legacy Workspace project is not supported")
        object.__setattr__(self, "project_id", project_id)

    @property
    def runtime_trusted(self) -> bool:
        """Return identity/PID trust; it is never part of serialized state."""

        return _validated_legacy_capture(self) is not None

    @property
    def null_workspace_rows_only(self) -> Literal[True]:
        return True

    @property
    def mutation_allowed(self) -> Literal[False]:
        return False

    def __repr__(self) -> str:
        return "LegacyWorkspaceRead(<redacted>)"


class WorkspaceStateAuthoritySnapshot(NamedTuple):
    """Immutable values from one registry-validated authority capture."""

    authority_proof: WorkspaceStateAuthority
    binding_proof: WorkspaceRunBinding
    installation_scope_id: str
    tenant_id: str
    workspace_id: str
    project_id: str
    profile_key: str
    agent_instance_id: str
    workspace_version: int
    agent_instance_version: int
    agent_enabled: bool

    def __repr__(self) -> str:
        return "WorkspaceStateAuthoritySnapshot(<redacted>)"

    def __str__(self) -> str:
        return "WorkspaceStateAuthoritySnapshot(<redacted>)"


class WorkspaceDescriptorScopeSnapshot(NamedTuple):
    """Immutable descriptor values; the proof must be revalidated downstream."""

    descriptor_proof: WorkspaceDescriptorScope
    installation_scope_id: str
    tenant_id: str
    workspace_id: str

    @property
    def content_read_allowed(self) -> Literal[False]:
        return False

    @property
    def mutation_allowed(self) -> Literal[False]:
        return False

    def __repr__(self) -> str:
        return "WorkspaceDescriptorScopeSnapshot(<redacted>)"

    def __str__(self) -> str:
        return "WorkspaceDescriptorScopeSnapshot(<redacted>)"


class LegacyWorkspaceReadSnapshot(NamedTuple):
    """Immutable legacy-row values; construction alone grants no authority."""

    legacy_proof: LegacyWorkspaceRead
    domain: LegacyStateDomain
    installation_scope_id: str
    tenant_id: str
    workspace_id: str
    project_id: str

    @property
    def null_workspace_rows_only(self) -> Literal[True]:
        return True

    @property
    def mutation_allowed(self) -> Literal[False]:
        return False

    def __repr__(self) -> str:
        return "LegacyWorkspaceReadSnapshot(<redacted>)"

    def __str__(self) -> str:
        return "LegacyWorkspaceReadSnapshot(<redacted>)"


@dataclass(frozen=True, slots=True, repr=False)
class _AuthorityCapture:
    authority_proof: WorkspaceStateAuthority
    binding_scope: WorkspaceRunScopeSnapshot
    workspace_version: int
    agent_instance_version: int
    agent_enabled: bool
    fingerprint: bytes

    def __repr__(self) -> str:
        return "AuthorityCapture(<redacted>)"


@dataclass(frozen=True, slots=True, repr=False)
class _DescriptorCapture:
    descriptor_proof: WorkspaceDescriptorScope
    installation_scope_id: str
    tenant_id: str
    workspace_id: str
    fingerprint: bytes

    def __repr__(self) -> str:
        return "DescriptorCapture(<redacted>)"


@dataclass(frozen=True, slots=True, repr=False)
class _LegacyCapture:
    legacy_proof: LegacyWorkspaceRead
    domain: LegacyStateDomain
    installation_scope_id: str
    tenant_id: str
    workspace_id: str
    project_id: str
    fingerprint: bytes

    def __repr__(self) -> str:
        return "LegacyCapture(<redacted>)"


_TrustedCapability = TypeVar(
    "_TrustedCapability",
    WorkspaceStateAuthority,
    WorkspaceDescriptorScope,
    LegacyWorkspaceRead,
)

_AUTHORITY_TYPE_TAG = b"workspace-state-authority-v1"
_DESCRIPTOR_TYPE_TAG = b"workspace-descriptor-scope-v1"
_LEGACY_TYPE_TAG = b"legacy-workspace-read-v1"


@dataclass(frozen=True, slots=True, repr=False)
class _TrustRecord:
    pid: int
    reference: weakref.ReferenceType[Any]
    type_tag: bytes
    fingerprint: bytes
    binding_reference: weakref.ReferenceType[WorkspaceRunBinding] | None = None
    registration_nonce: bytes = b""
    seal: bytes = b""

    def __repr__(self) -> str:
        return "_TrustRecord(<redacted>)"


_TRUSTED_STATE_AUTHORITIES: dict[int, _TrustRecord] = {}
_TRUSTED_DESCRIPTOR_SCOPES: dict[int, _TrustRecord] = {}
_TRUSTED_LEGACY_READS: dict[int, _TrustRecord] = {}


def _build_capability_trust_lane(
    registry: dict[int, _TrustRecord],
    *,
    expected_type: type[object],
    expected_tag: bytes,
    binding_required: bool,
) -> tuple[Any, Any]:
    # Capability weakref cleanup may run during seal/anchor allocations.
    # Keep cross-thread exclusion while allowing same-thread GC reentrancy.
    lock = threading.RLock()
    anchors: dict[int, tuple[object, ...]] = {}
    seal_key = secrets.token_bytes(hashlib.sha256().digest_size)
    lane_nonce = secrets.token_bytes(hashlib.sha256().digest_size)
    record_tag = b"workspace-capability-trust-record-v1"
    anchor_tag = b"workspace-capability-trust-anchor-v1"
    corrupt_tag = b"workspace-capability-trust-corrupt-v1"

    def frame(part: bytes) -> bytes:
        if type(part) is not bytes:
            raise ValueError("workspace capability trust record is invalid")
        return len(part).to_bytes(8, "big", signed=False) + part

    def integer_bytes(value: int) -> bytes:
        if type(value) is not int or value < 0:
            raise ValueError("workspace capability trust record is invalid")
        size = max(1, (value.bit_length() + 7) // 8)
        return value.to_bytes(size, "big", signed=False)

    def binding_reference_bytes(
        reference: weakref.ReferenceType[WorkspaceRunBinding] | None,
    ) -> bytes:
        if reference is None:
            return b"N"
        if type(reference) is not weakref.ReferenceType:
            raise ValueError("workspace capability trust record is invalid")
        return b"W" + integer_bytes(id(reference))

    def seal_record(
        *,
        object_id: int,
        pid: int,
        reference: weakref.ReferenceType[Any],
        type_tag: bytes,
        fingerprint: bytes,
        binding_reference: (weakref.ReferenceType[WorkspaceRunBinding] | None),
        registration_nonce: bytes,
    ) -> bytes:
        if (
            type(pid) is not int
            or pid < 1
            or type(reference) is not weakref.ReferenceType
            or type(type_tag) is not bytes
            or not hmac.compare_digest(type_tag, expected_tag)
            or type(fingerprint) is not bytes
            or len(fingerprint) != hashlib.sha256().digest_size
            or type(registration_nonce) is not bytes
            or len(registration_nonce) != hashlib.sha256().digest_size
            or (
                binding_required
                and type(binding_reference) is not weakref.ReferenceType
            )
            or (not binding_required and binding_reference is not None)
        ):
            raise ValueError("workspace capability trust record is invalid")
        body = b"".join(
            frame(part)
            for part in (
                record_tag,
                lane_nonce,
                expected_tag,
                integer_bytes(object_id),
                integer_bytes(pid),
                integer_bytes(id(reference)),
                type_tag,
                fingerprint,
                binding_reference_bytes(binding_reference),
                registration_nonce,
            )
        )
        return hmac.new(seal_key, body, hashlib.sha256).digest()

    def make_anchor(
        *,
        object_id: int,
        record_id: int,
        pid: int,
        reference_id: int,
        type_tag: bytes,
        fingerprint: bytes,
        binding_reference_id: int,
        registration_nonce: bytes,
        record_seal: bytes,
    ) -> tuple[object, ...]:
        body = b"".join(
            frame(part)
            for part in (
                anchor_tag,
                lane_nonce,
                expected_tag,
                integer_bytes(object_id),
                integer_bytes(record_id),
                integer_bytes(pid),
                integer_bytes(reference_id),
                fingerprint,
                integer_bytes(binding_reference_id),
                registration_nonce,
                record_seal,
            )
        )
        anchor_seal = hmac.new(seal_key, body, hashlib.sha256).digest()
        return (
            anchor_tag,
            object_id,
            record_id,
            pid,
            reference_id,
            type_tag,
            fingerprint,
            binding_reference_id,
            registration_nonce,
            record_seal,
            anchor_seal,
        )

    def anchor_layout_is_exact(anchor: object) -> bool:
        return (
            type(anchor) is tuple
            and len(anchor) == 11
            and type(anchor[0]) is bytes
            and type(anchor[1]) is int
            and type(anchor[2]) is int
            and type(anchor[3]) is int
            and type(anchor[4]) is int
            and type(anchor[5]) is bytes
            and type(anchor[6]) is bytes
            and type(anchor[7]) is int
            and type(anchor[8]) is bytes
            and type(anchor[9]) is bytes
            and type(anchor[10]) is bytes
        )

    def poison(object_id: int, reference_id: int) -> None:
        anchors[object_id] = (
            corrupt_tag,
            object_id,
            reference_id,
            secrets.token_bytes(hashlib.sha256().digest_size),
        )

    def pair_is_valid(
        capability: object,
        *,
        fingerprint: bytes,
        binding_proof: WorkspaceRunBinding | None,
    ) -> bool:
        if (
            type(capability) is not expected_type
            or type(fingerprint) is not bytes
            or len(fingerprint) != hashlib.sha256().digest_size
            or (binding_required and type(binding_proof) is not WorkspaceRunBinding)
            or (not binding_required and binding_proof is not None)
        ):
            return False
        object_id = id(capability)
        record = registry.get(object_id)
        anchor = anchors.get(object_id)
        if type(record) is not _TrustRecord:
            return False
        try:
            record_pid = record.pid
            record_reference = record.reference
            record_type_tag = record.type_tag
            record_fingerprint = record.fingerprint
            record_binding_reference = record.binding_reference
            record_registration_nonce = record.registration_nonce
            record_seal = record.seal
        except (AttributeError, RuntimeError, TypeError):
            return False
        if (
            type(record_pid) is not int
            or record_pid < 1
            or type(record_reference) is not weakref.ReferenceType
            or record_reference() is not capability
            or type(record_type_tag) is not bytes
            or type(record_fingerprint) is not bytes
            or len(record_fingerprint) != hashlib.sha256().digest_size
            or (
                binding_required
                and (
                    type(record_binding_reference) is not weakref.ReferenceType
                    or record_binding_reference() is not binding_proof
                )
            )
            or (not binding_required and record_binding_reference is not None)
            or type(record_registration_nonce) is not bytes
            or len(record_registration_nonce) != hashlib.sha256().digest_size
            or type(record_seal) is not bytes
            or len(record_seal) != hashlib.sha256().digest_size
            or not anchor_layout_is_exact(anchor)
        ):
            return False
        current_pid = os.getpid()
        if type(current_pid) is not int or current_pid < 1:
            return False
        try:
            expected_record_seal = seal_record(
                object_id=object_id,
                pid=record_pid,
                reference=record_reference,
                type_tag=record_type_tag,
                fingerprint=record_fingerprint,
                binding_reference=record_binding_reference,
                registration_nonce=record_registration_nonce,
            )
            expected_anchor = make_anchor(
                object_id=object_id,
                record_id=id(record),
                pid=record_pid,
                reference_id=id(record_reference),
                type_tag=record_type_tag,
                fingerprint=record_fingerprint,
                binding_reference_id=(
                    0
                    if record_binding_reference is None
                    else id(record_binding_reference)
                ),
                registration_nonce=record_registration_nonce,
                record_seal=record_seal,
            )
        except (AttributeError, TypeError, ValueError, UnicodeError):
            return False
        assert type(anchor) is tuple
        return (
            record_pid == current_pid
            and hmac.compare_digest(record_type_tag, expected_tag)
            and hmac.compare_digest(record_fingerprint, fingerprint)
            and hmac.compare_digest(record_seal, expected_record_seal)
            and anchor[:-1] == expected_anchor[:-1]
            and hmac.compare_digest(anchor[-1], expected_anchor[-1])
        )

    def register(
        capability: object,
        *,
        fingerprint: bytes,
        binding: WorkspaceRunBinding | None,
    ) -> None:
        if (
            type(capability) is not expected_type
            or type(fingerprint) is not bytes
            or len(fingerprint) != hashlib.sha256().digest_size
            or (binding_required and type(binding) is not WorkspaceRunBinding)
            or (not binding_required and binding is not None)
        ):
            raise TypeError("trusted capability registration is invalid")
        current_pid = os.getpid()
        if type(current_pid) is not int or current_pid < 1:
            raise _state_error(WORKSPACE_BINDING_UNTRUSTED)
        object_id = id(capability)

        def discard(
            reference: weakref.ReferenceType[Any],
            *,
            trusted_object_id: int = object_id,
        ) -> None:
            del reference
            with lock:
                registry.pop(trusted_object_id, None)
                anchors.pop(trusted_object_id, None)

        reference = weakref.ref(capability, discard)
        binding_reference = weakref.ref(binding) if binding is not None else None
        registration_nonce = secrets.token_bytes(hashlib.sha256().digest_size)
        record_seal = seal_record(
            object_id=object_id,
            pid=current_pid,
            reference=reference,
            type_tag=expected_tag,
            fingerprint=fingerprint,
            binding_reference=binding_reference,
            registration_nonce=registration_nonce,
        )
        record = _TrustRecord(
            pid=current_pid,
            reference=reference,
            type_tag=expected_tag,
            fingerprint=fingerprint,
            binding_reference=binding_reference,
            registration_nonce=registration_nonce,
            seal=record_seal,
        )
        anchor = make_anchor(
            object_id=object_id,
            record_id=id(record),
            pid=current_pid,
            reference_id=id(reference),
            type_tag=expected_tag,
            fingerprint=fingerprint,
            binding_reference_id=(
                0 if binding_reference is None else id(binding_reference)
            ),
            registration_nonce=registration_nonce,
            record_seal=record_seal,
        )
        with lock:
            if object_id in registry or object_id in anchors:
                raise TypeError("trusted capability identity is already registered")
            registry[object_id] = record
            anchors[object_id] = anchor

    def validate(
        capability: object,
        *,
        fingerprint: bytes,
        binding_proof: WorkspaceRunBinding | None,
    ) -> bool:
        object_id = id(capability)
        with lock:
            valid = pair_is_valid(
                capability,
                fingerprint=fingerprint,
                binding_proof=binding_proof,
            )
            if valid:
                return True
            anchor = anchors.get(object_id)
            if anchor is not None:
                reference_id = anchor[4] if anchor_layout_is_exact(anchor) else 0
                poison(object_id, reference_id)
            return False

    return register, validate


(
    _REGISTER_AUTHORITY_TRUST,
    _VALIDATE_AUTHORITY_TRUST,
) = _build_capability_trust_lane(
    _TRUSTED_STATE_AUTHORITIES,
    expected_type=WorkspaceStateAuthority,
    expected_tag=_AUTHORITY_TYPE_TAG,
    binding_required=True,
)
(
    _REGISTER_DESCRIPTOR_TRUST,
    _VALIDATE_DESCRIPTOR_TRUST,
) = _build_capability_trust_lane(
    _TRUSTED_DESCRIPTOR_SCOPES,
    expected_type=WorkspaceDescriptorScope,
    expected_tag=_DESCRIPTOR_TYPE_TAG,
    binding_required=False,
)
(
    _REGISTER_LEGACY_TRUST,
    _VALIDATE_LEGACY_TRUST,
) = _build_capability_trust_lane(
    _TRUSTED_LEGACY_READS,
    expected_type=LegacyWorkspaceRead,
    expected_tag=_LEGACY_TYPE_TAG,
    binding_required=False,
)


def _register_trust(
    registry: dict[int, _TrustRecord],
    capability: _TrustedCapability,
    *,
    type_tag: bytes,
    fingerprint: bytes,
    binding: WorkspaceRunBinding | None = None,
) -> None:
    if registry is _TRUSTED_STATE_AUTHORITIES:
        expected_tag = _AUTHORITY_TYPE_TAG
        register = _REGISTER_AUTHORITY_TRUST
    elif registry is _TRUSTED_DESCRIPTOR_SCOPES:
        expected_tag = _DESCRIPTOR_TYPE_TAG
        register = _REGISTER_DESCRIPTOR_TRUST
    elif registry is _TRUSTED_LEGACY_READS:
        expected_tag = _LEGACY_TYPE_TAG
        register = _REGISTER_LEGACY_TRUST
    else:
        raise TypeError("trusted capability registry is invalid")
    if type(type_tag) is not bytes or not hmac.compare_digest(type_tag, expected_tag):
        raise TypeError("trusted capability registration is invalid")
    register(
        capability,
        fingerprint=fingerprint,
        binding=binding,
    )


def _is_trusted(
    registry: dict[int, _TrustRecord],
    capability: object,
    *,
    expected_type: type[_TrustedCapability],
    type_tag: bytes,
    fingerprint: bytes,
    binding_proof: WorkspaceRunBinding | None = None,
) -> bool:
    if expected_type is WorkspaceStateAuthority:
        expected_registry = _TRUSTED_STATE_AUTHORITIES
        expected_tag = _AUTHORITY_TYPE_TAG
        validate = _VALIDATE_AUTHORITY_TRUST
    elif expected_type is WorkspaceDescriptorScope:
        expected_registry = _TRUSTED_DESCRIPTOR_SCOPES
        expected_tag = _DESCRIPTOR_TYPE_TAG
        validate = _VALIDATE_DESCRIPTOR_TRUST
    elif expected_type is LegacyWorkspaceRead:
        expected_registry = _TRUSTED_LEGACY_READS
        expected_tag = _LEGACY_TYPE_TAG
        validate = _VALIDATE_LEGACY_TRUST
    else:
        return False
    if (
        registry is not expected_registry
        or type(capability) is not expected_type
        or type(type_tag) is not bytes
        or not hmac.compare_digest(type_tag, expected_tag)
    ):
        return False
    return validate(
        capability,
        fingerprint=fingerprint,
        binding_proof=binding_proof,
    )


def _scope_values(scope: WorkspaceRunScopeSnapshot) -> tuple[str, ...]:
    return (
        scope.installation_scope_id,
        scope.tenant_id,
        scope.workspace_id,
        scope.project_id,
        scope.profile_key,
        scope.agent_instance_id,
    )


def _exact_text_matches(supplied: object, actual: object) -> bool:
    if supplied is None:
        return True
    supplied_bytes = _strict_utf8_bytes(supplied)
    actual_bytes = _strict_utf8_bytes(actual)
    return (
        supplied_bytes is not None
        and actual_bytes is not None
        and hmac.compare_digest(supplied_bytes, actual_bytes)
    )


def _exact_required_text_matches(supplied: object, actual: object) -> bool:
    return supplied is not None and _exact_text_matches(supplied, actual)


def _strict_utf8_bytes(value: object) -> bytes | None:
    if type(value) is not str:
        return None
    try:
        return value.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        return None


def _capability_digest(type_tag: bytes, *parts: bytes) -> bytes:
    digest = hashlib.sha256()
    for part in (type_tag, *parts):
        if type(part) is not bytes:
            raise TypeError("trusted capability digest part must be bytes")
        digest.update(len(part).to_bytes(8, "big", signed=False))
        digest.update(part)
    return digest.digest()


def _binding_fingerprint_parts(
    scope: object,
) -> tuple[bytes, bytes, bytes, bytes, bytes, bytes] | None:
    if type(scope) is not WorkspaceRunScopeSnapshot:
        return None
    encoded = tuple(_strict_utf8_bytes(value) for value in _scope_values(scope))
    if any(value is None for value in encoded):
        return None
    return encoded  # type: ignore[return-value]


def _capture_authority(
    authority: object,
) -> _AuthorityCapture | None:
    if type(authority) is not WorkspaceStateAuthority:
        return None
    try:
        binding_proof = authority.binding
        workspace_version = authority.workspace_version
        agent_instance_version = authority.agent_instance_version
        agent_enabled = authority.agent_enabled
    except (AttributeError, TypeError):
        return None
    binding_scope = _validated_workspace_run_scope(binding_proof)
    binding_parts = _binding_fingerprint_parts(binding_scope)
    if (
        binding_parts is None
        or type(workspace_version) is not int
        or workspace_version < 1
        or workspace_version > _MAX_STATE_INTEGER
        or type(agent_instance_version) is not int
        or agent_instance_version < 1
        or agent_instance_version > _MAX_STATE_INTEGER
        or type(agent_enabled) is not bool
    ):
        return None
    assert binding_scope is not None
    fingerprint = _capability_digest(
        _AUTHORITY_TYPE_TAG,
        *binding_parts,
        workspace_version.to_bytes(8, "big", signed=False),
        agent_instance_version.to_bytes(8, "big", signed=False),
        b"\x01" if agent_enabled else b"\x00",
    )
    return _AuthorityCapture(
        authority_proof=authority,
        binding_scope=binding_scope,
        workspace_version=workspace_version,
        agent_instance_version=agent_instance_version,
        agent_enabled=agent_enabled,
        fingerprint=fingerprint,
    )


def _capture_descriptor(
    scope: object,
) -> _DescriptorCapture | None:
    if type(scope) is not WorkspaceDescriptorScope:
        return None
    try:
        installation_scope_id = scope.installation_scope_id
        tenant_id = scope.tenant_id
        workspace_id = scope.workspace_id
    except (AttributeError, TypeError):
        return None
    parts = (
        _strict_utf8_bytes(installation_scope_id),
        _strict_utf8_bytes(tenant_id),
        _strict_utf8_bytes(workspace_id),
    )
    if any(part is None for part in parts):
        return None
    fingerprint = _capability_digest(
        _DESCRIPTOR_TYPE_TAG,
        *parts,  # type: ignore[arg-type]
    )
    return _DescriptorCapture(
        descriptor_proof=scope,
        installation_scope_id=installation_scope_id,
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        fingerprint=fingerprint,
    )


def _capture_legacy(token: object) -> _LegacyCapture | None:
    if type(token) is not LegacyWorkspaceRead:
        return None
    try:
        domain = token.domain
        installation_scope_id = token.installation_scope_id
        tenant_id = token.tenant_id
        workspace_id = token.workspace_id
        project_id = token.project_id
    except (AttributeError, TypeError):
        return None
    if type(domain) is not LegacyStateDomain:
        return None
    parts = (
        _strict_utf8_bytes(domain.value),
        _strict_utf8_bytes(installation_scope_id),
        _strict_utf8_bytes(tenant_id),
        _strict_utf8_bytes(workspace_id),
        _strict_utf8_bytes(project_id),
    )
    if any(part is None for part in parts):
        return None
    fingerprint = _capability_digest(
        _LEGACY_TYPE_TAG,
        *parts,  # type: ignore[arg-type]
    )
    return _LegacyCapture(
        legacy_proof=token,
        domain=domain,
        installation_scope_id=installation_scope_id,
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        project_id=project_id,
        fingerprint=fingerprint,
    )


def _authority_fingerprint(authority: object) -> bytes | None:
    capture = _capture_authority(authority)
    return None if capture is None else capture.fingerprint


def _descriptor_fingerprint(scope: object) -> bytes | None:
    capture = _capture_descriptor(scope)
    return None if capture is None else capture.fingerprint


def _legacy_fingerprint(token: object) -> bytes | None:
    capture = _capture_legacy(token)
    return None if capture is None else capture.fingerprint


def _validated_authority_capture(
    authority: object,
) -> _AuthorityCapture | None:
    capture = _capture_authority(authority)
    if capture is None:
        return None
    if not _is_trusted(
        _TRUSTED_STATE_AUTHORITIES,
        capture.authority_proof,
        expected_type=WorkspaceStateAuthority,
        type_tag=_AUTHORITY_TYPE_TAG,
        fingerprint=capture.fingerprint,
        binding_proof=capture.binding_scope.binding_proof,
    ):
        return None
    return capture


def _validated_descriptor_capture(
    scope: object,
) -> _DescriptorCapture | None:
    capture = _capture_descriptor(scope)
    if capture is None:
        return None
    if not _is_trusted(
        _TRUSTED_DESCRIPTOR_SCOPES,
        capture.descriptor_proof,
        expected_type=WorkspaceDescriptorScope,
        type_tag=_DESCRIPTOR_TYPE_TAG,
        fingerprint=capture.fingerprint,
    ):
        return None
    return capture


def _validated_legacy_capture(
    token: object,
) -> _LegacyCapture | None:
    capture = _capture_legacy(token)
    if capture is None:
        return None
    if not _is_trusted(
        _TRUSTED_LEGACY_READS,
        capture.legacy_proof,
        expected_type=LegacyWorkspaceRead,
        type_tag=_LEGACY_TYPE_TAG,
        fingerprint=capture.fingerprint,
    ):
        return None
    return capture


def _trusted_workspace_state_authority(
    *,
    binding: WorkspaceRunBinding,
    workspace_version: int,
    agent_instance_version: int,
    agent_enabled: bool,
) -> WorkspaceStateAuthority:
    """Mint authority after Workspace Control validates one stable snapshot."""

    binding_scope = require_state_write_binding(binding)
    owned_binding = _trusted_workspace_run_binding(
        installation_scope_id=binding_scope.installation_scope_id,
        tenant_id=binding_scope.tenant_id,
        workspace_id=binding_scope.workspace_id,
        project_id=binding_scope.project_id,
        profile_key=binding_scope.profile_key,
        agent_instance_id=binding_scope.agent_instance_id,
    )
    authority = WorkspaceStateAuthority(
        binding=owned_binding,
        workspace_version=workspace_version,
        agent_instance_version=agent_instance_version,
        agent_enabled=agent_enabled,
    )
    capture = _capture_authority(authority)
    if capture is None:
        raise _state_error(WORKSPACE_BINDING_UNTRUSTED)
    _register_trust(
        _TRUSTED_STATE_AUTHORITIES,
        authority,
        type_tag=_AUTHORITY_TYPE_TAG,
        fingerprint=capture.fingerprint,
        binding=capture.binding_scope.binding_proof,
    )
    return authority


def _trusted_workspace_descriptor_scope(
    *,
    installation_scope_id: str,
    tenant_id: str,
    workspace_id: str,
) -> WorkspaceDescriptorScope:
    """Mint payload-free lookup scope from Workspace Control state."""

    scope = WorkspaceDescriptorScope(
        installation_scope_id=installation_scope_id,
        tenant_id=tenant_id,
        workspace_id=workspace_id,
    )
    capture = _capture_descriptor(scope)
    if capture is None:
        raise _state_error(WORKSPACE_BINDING_UNTRUSTED)
    _register_trust(
        _TRUSTED_DESCRIPTOR_SCOPES,
        scope,
        type_tag=_DESCRIPTOR_TYPE_TAG,
        fingerprint=capture.fingerprint,
    )
    return scope


def _trusted_legacy_workspace_read(
    *,
    domain: LegacyStateDomain | str,
    installation_scope_id: str,
    tenant_id: str,
    workspace_id: str,
    project_id: str,
) -> LegacyWorkspaceRead:
    """Mint one read-only legacy bucket after the factory proves uniqueness."""

    normalized_domain = _normalize_legacy_domain(domain)
    try:
        normalized_project = _canonical_text(
            project_id,
            "project_id",
            maximum=64,
            key=True,
        )
    except (TypeError, ValueError) as exc:
        raise _state_error(WORKSPACE_STATE_LEGACY_AMBIGUOUS) from exc
    if normalized_domain is None or normalized_project not in COMMUNITY_PROFILE_KEYS:
        raise _state_error(WORKSPACE_STATE_LEGACY_AMBIGUOUS)
    token = LegacyWorkspaceRead(
        domain=normalized_domain,
        installation_scope_id=installation_scope_id,
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        project_id=normalized_project,
    )
    capture = _capture_legacy(token)
    if capture is None:
        raise _state_error(WORKSPACE_STATE_LEGACY_AMBIGUOUS)
    _register_trust(
        _TRUSTED_LEGACY_READS,
        token,
        type_tag=_LEGACY_TYPE_TAG,
        fingerprint=capture.fingerprint,
    )
    return token


def require_state_write_binding(
    binding: WorkspaceRunBinding | None,
    *,
    installation_scope_id: str | None = None,
    tenant_id: str | None = None,
    workspace_id: str | None = None,
    project_id: str | None = None,
    profile_key: str | None = None,
    agent_instance_id: str | None = None,
) -> WorkspaceRunScopeSnapshot:
    """Return one registry-validated, immutable binding observation."""

    if binding is None:
        raise _state_error(WORKSPACE_BINDING_REQUIRED)
    scope = _validated_workspace_run_scope(binding)
    if scope is None:
        raise _state_error(WORKSPACE_BINDING_UNTRUSTED)
    expected = (
        installation_scope_id,
        tenant_id,
        workspace_id,
        project_id,
        profile_key,
        agent_instance_id,
    )
    for supplied, actual in zip(expected, _scope_values(scope), strict=True):
        if not _exact_text_matches(supplied, actual):
            raise _state_error(WORKSPACE_BINDING_MISMATCH)
    return scope


def require_workspace_state_authority(
    authority: WorkspaceStateAuthority | None,
    *,
    require_enabled: bool = True,
    workspace_version: int | None = None,
    agent_instance_version: int | None = None,
) -> WorkspaceStateAuthoritySnapshot:
    """Return one trusted, current Workspace/Agent authority observation."""

    if type(require_enabled) is not bool:
        raise TypeError("require_enabled must be a bool")
    if authority is None or type(authority) is not WorkspaceStateAuthority:
        raise _state_error(WORKSPACE_BINDING_UNTRUSTED)
    if workspace_version is not None:
        _positive_version(workspace_version, "workspace_version")
    if agent_instance_version is not None:
        _positive_version(
            agent_instance_version,
            "agent_instance_version",
        )
    capture = _validated_authority_capture(authority)
    if capture is None:
        raise _state_error(WORKSPACE_BINDING_UNTRUSTED)
    if (
        workspace_version is not None and workspace_version != capture.workspace_version
    ) or (
        agent_instance_version is not None
        and agent_instance_version != capture.agent_instance_version
    ):
        raise _state_error(WORKSPACE_BINDING_MISMATCH)
    if require_enabled and capture.agent_enabled is not True:
        raise _state_error(WORKSPACE_STATE_AGENT_DISABLED)
    scope = capture.binding_scope
    return WorkspaceStateAuthoritySnapshot(
        authority_proof=capture.authority_proof,
        binding_proof=scope.binding_proof,
        installation_scope_id=scope.installation_scope_id,
        tenant_id=scope.tenant_id,
        workspace_id=scope.workspace_id,
        project_id=scope.project_id,
        profile_key=scope.profile_key,
        agent_instance_id=scope.agent_instance_id,
        workspace_version=capture.workspace_version,
        agent_instance_version=capture.agent_instance_version,
        agent_enabled=capture.agent_enabled,
    )


def require_workspace_descriptor_scope(
    scope: WorkspaceDescriptorScope | None,
    *,
    installation_scope_id: str | None = None,
    tenant_id: str | None = None,
    workspace_id: str | None = None,
) -> WorkspaceDescriptorScopeSnapshot:
    """Return one trusted descriptor-only observation and exact scope match."""

    if scope is None or type(scope) is not WorkspaceDescriptorScope:
        raise _state_error(WORKSPACE_BINDING_UNTRUSTED)
    capture = _validated_descriptor_capture(scope)
    if capture is None:
        raise _state_error(WORKSPACE_BINDING_UNTRUSTED)
    expected = (installation_scope_id, tenant_id, workspace_id)
    actual = (
        capture.installation_scope_id,
        capture.tenant_id,
        capture.workspace_id,
    )
    if any(
        not _exact_text_matches(supplied, observed)
        for supplied, observed in zip(expected, actual, strict=True)
    ):
        raise _state_error(WORKSPACE_BINDING_MISMATCH)
    return WorkspaceDescriptorScopeSnapshot(
        descriptor_proof=capture.descriptor_proof,
        installation_scope_id=capture.installation_scope_id,
        tenant_id=capture.tenant_id,
        workspace_id=capture.workspace_id,
    )


def require_legacy_workspace_read(
    token: LegacyWorkspaceRead | None,
    *,
    domain: LegacyStateDomain | str,
    installation_scope_id: str,
    tenant_id: str,
    workspace_id: str,
    project_id: str,
    row_workspace_id: str | None,
) -> LegacyWorkspaceReadSnapshot:
    """Return one trusted legacy-row observation after exact bucket matching."""

    if token is None or type(token) is not LegacyWorkspaceRead:
        raise _state_error(WORKSPACE_STATE_LEGACY_READ_DISABLED)
    capture = _validated_legacy_capture(token)
    if capture is None:
        raise _state_error(WORKSPACE_STATE_LEGACY_READ_DISABLED)
    normalized_domain = _normalize_legacy_domain(domain)
    if normalized_domain is None:
        raise _state_error(WORKSPACE_STATE_LEGACY_AMBIGUOUS)
    if row_workspace_id is not None:
        raise _state_error(WORKSPACE_STATE_LEGACY_READ_DISABLED)
    if (
        capture.domain is not normalized_domain
        or not _exact_required_text_matches(
            installation_scope_id,
            capture.installation_scope_id,
        )
        or not _exact_required_text_matches(tenant_id, capture.tenant_id)
        or not _exact_required_text_matches(workspace_id, capture.workspace_id)
        or not _exact_required_text_matches(project_id, capture.project_id)
    ):
        raise _state_error(WORKSPACE_STATE_LEGACY_AMBIGUOUS)
    return LegacyWorkspaceReadSnapshot(
        legacy_proof=capture.legacy_proof,
        domain=capture.domain,
        installation_scope_id=capture.installation_scope_id,
        tenant_id=capture.tenant_id,
        workspace_id=capture.workspace_id,
        project_id=capture.project_id,
    )


def binding_digest(binding: WorkspaceRunBinding) -> str:
    """Return the stable, domain-separated digest of a trusted six-field scope."""

    trusted = require_state_write_binding(binding)
    body = json.dumps(
        {
            "agent_instance_id": trusted.agent_instance_id,
            "hash_version": BINDING_DIGEST_VERSION_V2,
            "installation_scope_id": trusted.installation_scope_id,
            "profile_key": trusted.profile_key,
            "project_id": trusted.project_id,
            "tenant_id": trusted.tenant_id,
            "workspace_id": trusted.workspace_id,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def binding_namespace_v2(
    binding: WorkspaceRunBinding,
    business_key: str,
) -> str:
    """Namespace a runtime key without exposing raw scope or business IDs."""

    if type(business_key) is not str:
        raise TypeError("business_key must be a string")
    if (
        not business_key
        or business_key != business_key.strip()
        or len(business_key) > 4096
    ):
        raise ValueError("business_key must be non-empty canonical text")
    business_digest = hashlib.sha256(business_key.encode("utf-8")).hexdigest()
    return f"{BINDING_NAMESPACE_VERSION_V2}:{binding_digest(binding)}:{business_digest}"


class _DuplicateJsonKey(ValueError):
    pass


def _reject_duplicate_json_pairs(
    pairs: list[tuple[str, Any]],
) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise _DuplicateJsonKey
        value[key] = item
    return value


def _reject_json_constant(_value: str) -> None:
    raise ValueError("non-finite JSON number")


_RUN_EVENT_INVALID = object()


def _normalize_json_value(
    value: Any,
    *,
    depth: int,
    node_budget: list[int],
    byte_budget: list[int],
) -> Any:
    if (
        type(depth) is not int
        or depth < 0
        or depth > _RUN_EVENT_MAX_JSON_DEPTH
        or type(node_budget) is not list
        or len(node_budget) != 1
        or type(node_budget[0]) is not int
        or type(byte_budget) is not list
        or len(byte_budget) != 1
        or type(byte_budget[0]) is not int
    ):
        raise ValueError("JSON payload budget is invalid")
    node_budget[0] += 1
    if node_budget[0] > _RUN_EVENT_MAX_JSON_NODES:
        raise ValueError("JSON payload node budget is exceeded")
    if value is None or type(value) in {bool, int}:
        return value
    if type(value) is str:
        remaining = _RUN_EVENT_MAX_PAYLOAD_UTF8_BYTES - byte_budget[0]
        if remaining < 0 or len(value) > remaining:
            raise ValueError("JSON payload byte budget is exceeded")
        normalized_text = _normalize_unicode_scalar_text(value)
        encoded_text = normalized_text.encode("utf-8", errors="strict")
        byte_budget[0] += len(encoded_text)
        if byte_budget[0] > _RUN_EVENT_MAX_PAYLOAD_UTF8_BYTES:
            raise ValueError("JSON payload byte budget is exceeded")
        return normalized_text
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("non-finite JSON number")
        return value
    if type(value) is list:
        snapshot = value.copy()
        return [
            _normalize_json_value(
                item,
                depth=depth + 1,
                node_budget=node_budget,
                byte_budget=byte_budget,
            )
            for item in snapshot
        ]
    if type(value) is dict:
        snapshot = value.copy()
        normalized: dict[str, Any] = {}
        for key, item in snapshot.items():
            if type(key) is not str:
                raise TypeError("JSON object keys must be strings")
            remaining = _RUN_EVENT_MAX_PAYLOAD_UTF8_BYTES - byte_budget[0]
            if remaining < 0 or len(key) > remaining:
                raise ValueError("JSON payload byte budget is exceeded")
            normalized_key = _normalize_unicode_scalar_text(key)
            encoded_key = normalized_key.encode("utf-8", errors="strict")
            byte_budget[0] += len(encoded_key)
            if byte_budget[0] > _RUN_EVENT_MAX_PAYLOAD_UTF8_BYTES:
                raise ValueError("JSON payload byte budget is exceeded")
            if normalized_key in normalized:
                raise ValueError("normalized JSON object key is duplicated")
            normalized[normalized_key] = _normalize_json_value(
                item,
                depth=depth + 1,
                node_budget=node_budget,
                byte_budget=byte_budget,
            )
        return normalized
    raise TypeError("value is not JSON serializable")


def _try_canonical_payload_json(value: object) -> str | object:
    try:
        if type(value) is str:
            if len(value) > _RUN_EVENT_MAX_PAYLOAD_UTF8_BYTES:
                raise ValueError("payload_json exceeds its maximum size")
            encoded_input = value.encode("utf-8", errors="strict")
            if len(encoded_input) > _RUN_EVENT_MAX_PAYLOAD_UTF8_BYTES:
                raise ValueError("payload_json exceeds its maximum size")
            payload = json.loads(
                value,
                object_pairs_hook=_reject_duplicate_json_pairs,
                parse_constant=_reject_json_constant,
            )
        elif type(value) is dict:
            payload = value
        else:
            raise TypeError("payload_json must be a JSON object")
        if type(payload) is not dict:
            raise TypeError("payload_json must be a JSON object")
        normalized_payload = _normalize_json_value(
            payload,
            depth=0,
            node_budget=[0],
            byte_budget=[0],
        )
        if type(normalized_payload) is not dict:
            raise TypeError("payload_json must be a JSON object")
        body = json.dumps(
            normalized_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        encoded_body = body.encode("utf-8", errors="strict")
        if len(encoded_body) > _RUN_EVENT_MAX_PAYLOAD_UTF8_BYTES:
            raise ValueError("payload_json exceeds its maximum size")
        return body
    except (
        json.JSONDecodeError,
        RecursionError,
        TypeError,
        ValueError,
        UnicodeEncodeError,
    ):
        return _RUN_EVENT_INVALID


def _canonical_payload_json(value: object) -> str:
    body = _try_canonical_payload_json(value)
    if type(body) is not str:
        raise _state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
    return body


def _try_canonical_created_at(value: object) -> str | object:
    try:
        if type(value) is datetime:
            parsed = value
        elif type(value) is str:
            if not value or value != value.strip():
                raise ValueError("created_at is not canonical text")
            iso_value = f"{value[:-1]}+00:00" if value.endswith("Z") else value
            parsed = datetime.fromisoformat(iso_value)
        else:
            raise TypeError("created_at must be datetime or ISO text")
        if (
            type(parsed) is not datetime
            or type(parsed.tzinfo) is not timezone
            or parsed.utcoffset() is None
        ):
            raise ValueError("created_at must include a UTC offset")
        return (
            parsed.astimezone(UTC)
            .isoformat(timespec="microseconds")
            .replace("+00:00", "Z")
        )
    except (
        RuntimeError,
        TypeError,
        ValueError,
        OverflowError,
        UnicodeError,
    ):
        return _RUN_EVENT_INVALID


def _canonical_created_at(value: object) -> str:
    created_at = _try_canonical_created_at(value)
    if type(created_at) is not str:
        raise _state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
    return created_at


def _try_run_event_text(
    value: object,
    field_name: str,
    *,
    maximum: int = 256,
    key: bool = False,
) -> str | object:
    try:
        return _canonical_text(
            value,
            field_name,
            maximum=maximum,
            key=key,
        )
    except (RuntimeError, TypeError, ValueError, UnicodeError):
        return _RUN_EVENT_INVALID


def _try_run_event_positive_integer(
    value: object,
    field_name: str,
) -> int | object:
    try:
        return _positive_version(value, field_name)
    except (RuntimeError, TypeError, ValueError):
        return _RUN_EVENT_INVALID


def normalize_run_event_v2_fields(
    fields: dict[str, object],
) -> dict[str, object]:
    """Normalize the exact v2 preimage fields without mutating the input."""

    if type(fields) is not dict:
        raise _state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
    snapshot = fields.copy()
    raw_keys = tuple(snapshot)
    if any(type(key) is not str for key in raw_keys):
        raise _state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
    keys = set(raw_keys)
    allowed = set(RUN_EVENT_V2_CANONICAL_FIELDS)
    if keys.difference(allowed):
        raise _state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
    if _RUN_EVENT_V2_REQUIRED_FIELDS.difference(keys):
        raise _state_error(WORKSPACE_STATE_INTEGRITY_ERROR)

    normalized = snapshot
    for field_name in _RUN_EVENT_V2_OPTIONAL_FIELDS:
        normalized.setdefault(field_name, None)
    normalized.setdefault("hash_version", RUN_EVENT_HASH_VERSION_V2)
    if not _exact_required_text_matches(
        normalized["hash_version"],
        RUN_EVENT_HASH_VERSION_V2,
    ):
        raise _state_error(WORKSPACE_STATE_INTEGRITY_ERROR)

    for field_name in (
        "event_id",
        "installation_scope_id",
        "tenant_id",
        "workspace_id",
        "run_id",
        "agent_instance_id",
        "event_type",
    ):
        normalized_value = _try_run_event_text(
            normalized[field_name],
            field_name,
        )
        if type(normalized_value) is not str:
            raise _state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
        normalized[field_name] = normalized_value
    for field_name in ("project", "profile_key"):
        normalized_value = _try_run_event_text(
            normalized[field_name],
            field_name,
            maximum=64,
            key=True,
        )
        if type(normalized_value) is not str:
            raise _state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
        normalized[field_name] = normalized_value
    for field_name in _RUN_EVENT_V2_OPTIONAL_FIELDS:
        value = normalized[field_name]
        if value is None:
            continue
        normalized_value = _try_run_event_text(value, field_name)
        if type(normalized_value) is not str:
            raise _state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
        normalized[field_name] = normalized_value
    normalized_seq = _try_run_event_positive_integer(
        normalized["seq"],
        "seq",
    )
    if type(normalized_seq) is not int:
        raise _state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
    normalized["seq"] = normalized_seq
    normalized["payload_json"] = _canonical_payload_json(normalized["payload_json"])
    normalized["created_at"] = _canonical_created_at(normalized["created_at"])

    return {
        field_name: normalized[field_name]
        for field_name in RUN_EVENT_V2_CANONICAL_FIELDS
    }


def canonical_run_event_v2(fields: dict[str, object]) -> str:
    """Serialize the exact cross-backend v2 hash preimage."""

    normalized = normalize_run_event_v2_fields(fields)
    try:
        body = json.dumps(
            normalized,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        body.encode("utf-8", errors="strict")
        return body
    except (
        RecursionError,
        TypeError,
        ValueError,
        UnicodeEncodeError,
    ):
        pass
    raise _state_error(WORKSPACE_STATE_INTEGRITY_ERROR)


def hash_run_event_v2(fields: dict[str, object]) -> str:
    """Return ``sha256(UTF-8(canonical_run_event_v2(fields)))``."""

    body = canonical_run_event_v2(fields)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class WorkspaceStateDriftReason(StrEnum):
    """Fixed low-cardinality reasons allowed in a drift latch."""

    SECONDARY_WRITE_FAILED = "secondary_write_failed"
    CAPABILITY_MISMATCH = "capability_mismatch"
    HEAD_MISMATCH = "head_mismatch"
    DESCRIPTOR_MISMATCH = "descriptor_mismatch"
    PAYLOAD_MISMATCH = "payload_mismatch"
    POST_WRITE_MISMATCH = "post_write_mismatch"
    PROCESS_CHANGED = "process_changed"


_DRIFT_REASON_BY_VALUE = {member.value: member for member in WorkspaceStateDriftReason}


@dataclass(frozen=True, slots=True)
class WorkspaceStateDriftSnapshot:
    latched: bool
    reason: WorkspaceStateDriftReason | None
    subject_digest: str | None
    generation: int
    writes_accepted: bool


@dataclass(frozen=True, slots=True, weakref_slot=True, repr=False)
class WorkspaceStateRecoveryTicket:
    """Identity-bound, one-use proof authorizing one recovery attempt."""

    pid: int
    generation: int
    _nonce: bytes

    def __post_init__(self) -> None:
        if (
            type(self.pid) is not int
            or type(self.generation) is not int
            or self.generation < 0
            or type(self._nonce) is not bytes
            or len(self._nonce) != hashlib.sha256().digest_size
        ):
            raise TypeError("workspace state recovery ticket is invalid")

    def __repr__(self) -> str:
        return "WorkspaceStateRecoveryTicket(<redacted>)"

    def __copy__(self) -> WorkspaceStateRecoveryTicket:
        return WorkspaceStateRecoveryTicket(
            pid=self.pid,
            generation=self.generation,
            _nonce=self._nonce,
        )

    def __deepcopy__(
        self,
        memo: dict[int, object],
    ) -> WorkspaceStateRecoveryTicket:
        del memo
        return self.__copy__()

    def __reduce_ex__(self, protocol: int) -> object:
        del protocol
        raise TypeError("WorkspaceStateRecoveryTicket cannot be serialized")


_DRIFT_NONCE_SIZE = hashlib.sha256().digest_size
_DRIFT_CELL_TYPE_TAG = b"workspace-state-drift-cell-v1"
_DRIFT_ANCHOR_TYPE_TAG = b"workspace-state-drift-anchor-v1"


@dataclass(frozen=True, slots=True, repr=False)
class _DriftCell:
    """Sealed closure-owned state; never returned by a public API."""

    latch_object_id: int
    latch_reference: weakref.ReferenceType[Any]
    instance_nonce: bytes
    pid: int
    latched: bool
    reason: WorkspaceStateDriftReason | None
    subject_digest: str | None
    generation: int
    writes_accepted: bool
    state_nonce: bytes
    active_ticket_reference: weakref.ReferenceType[WorkspaceStateRecoveryTicket] | None
    active_ticket_object_id: int | None
    active_ticket_generation: int | None
    active_ticket_nonce_digest: bytes | None
    seal: bytes

    def __repr__(self) -> str:
        return "_DriftCell(<redacted>)"


@dataclass(frozen=True, slots=True, repr=False)
class _DriftEntry:
    """Current-entry pointer forming the closure store rollback anchor."""

    latch_reference: weakref.ReferenceType[Any]
    instance_nonce: bytes
    current: _DriftCell

    def __repr__(self) -> str:
        return "_DriftEntry(<redacted>)"


@dataclass(frozen=True, slots=True, repr=False)
class _VerifiedDriftCapture:
    """Detached, single-read view of one fully verified drift-store pair."""

    entry: _DriftEntry
    anchor: tuple[object, ...]
    latch_reference: weakref.ReferenceType[Any]
    instance_nonce: bytes
    cell: _DriftCell
    transition_counter: int
    pid: int
    latched: bool
    reason: WorkspaceStateDriftReason | None
    subject_digest: str | None
    generation: int
    writes_accepted: bool
    state_nonce: bytes
    active_ticket_reference: weakref.ReferenceType[WorkspaceStateRecoveryTicket] | None
    active_ticket: WorkspaceStateRecoveryTicket | None
    active_ticket_object_id: int | None
    active_ticket_generation: int | None
    active_ticket_nonce_digest: bytes | None
    cell_seal: bytes

    def __repr__(self) -> str:
        return "_VerifiedDriftCapture(<redacted>)"


def _build_drift_store() -> tuple[Any, ...]:
    """Build one closure-owned, sealed state store for every live latch."""

    entries: dict[int, _DriftEntry] = {}
    anchors: dict[int, tuple[object, ...]] = {}
    guard = threading.RLock()
    reason_seal_values = (
        (
            WorkspaceStateDriftReason.SECONDARY_WRITE_FAILED,
            b"secondary_write_failed",
        ),
        (
            WorkspaceStateDriftReason.CAPABILITY_MISMATCH,
            b"capability_mismatch",
        ),
        (WorkspaceStateDriftReason.HEAD_MISMATCH, b"head_mismatch"),
        (
            WorkspaceStateDriftReason.DESCRIPTOR_MISMATCH,
            b"descriptor_mismatch",
        ),
        (
            WorkspaceStateDriftReason.PAYLOAD_MISMATCH,
            b"payload_mismatch",
        ),
        (
            WorkspaceStateDriftReason.POST_WRITE_MISMATCH,
            b"post_write_mismatch",
        ),
        (WorkspaceStateDriftReason.PROCESS_CHANGED, b"process_changed"),
    )
    seal_key = secrets.token_bytes(_DRIFT_NONCE_SIZE)
    if type(seal_key) is not bytes or len(seal_key) != _DRIFT_NONCE_SIZE:
        raise RuntimeError("workspace state drift store initialization failed")
    anchor_lane_nonce = secrets.token_bytes(_DRIFT_NONCE_SIZE)
    if (
        type(anchor_lane_nonce) is not bytes
        or len(anchor_lane_nonce) != _DRIFT_NONCE_SIZE
    ):
        raise RuntimeError("workspace state drift store initialization failed")

    def fail_closed() -> WorkspaceStateError:
        return _state_error(WORKSPACE_STATE_BACKEND_DRIFT)

    def current_pid() -> int:
        pid = os.getpid()
        if type(pid) is not int or pid < 1:
            raise fail_closed()
        return pid

    def fresh_nonce(*, recovery: bool = False) -> bytes:
        nonce = secrets.token_bytes(_DRIFT_NONCE_SIZE)
        if type(nonce) is not bytes or len(nonce) != _DRIFT_NONCE_SIZE:
            code = (
                WORKSPACE_STATE_RECOVERY_STALE
                if recovery
                else WORKSPACE_STATE_BACKEND_DRIFT
            )
            raise _state_error(code)
        return nonce

    def framed(part: bytes) -> bytes:
        if type(part) is not bytes:
            raise fail_closed()
        return len(part).to_bytes(8, "big", signed=False) + part

    def integer_bytes(value: int) -> bytes:
        if type(value) is not int or value < 0:
            raise fail_closed()
        return str(value).encode("ascii")

    def optional_integer_bytes(value: int | None) -> bytes:
        if value is None:
            return b"N"
        return b"I" + integer_bytes(value)

    def optional_bytes(value: bytes | None) -> bytes:
        if value is None:
            return b"N"
        if type(value) is not bytes:
            raise fail_closed()
        return b"B" + value

    def optional_text(value: str | None) -> bytes:
        if value is None:
            return b"N"
        encoded = _strict_utf8_bytes(value)
        if encoded is None:
            raise fail_closed()
        return b"T" + encoded

    def fixed_reason_bytes(
        reason: WorkspaceStateDriftReason | None,
    ) -> bytes:
        if reason is None:
            return b"N"
        for registered_reason, encoded in reason_seal_values:
            if reason is registered_reason:
                return b"R" + encoded
        raise fail_closed()

    def seal_values(
        *,
        latch_object_id: int,
        latch_reference: weakref.ReferenceType[Any],
        instance_nonce: bytes,
        pid: int,
        latched: bool,
        reason: WorkspaceStateDriftReason | None,
        subject_digest: str | None,
        generation: int,
        writes_accepted: bool,
        state_nonce: bytes,
        active_ticket_reference: (
            weakref.ReferenceType[WorkspaceStateRecoveryTicket] | None
        ),
        active_ticket_object_id: int | None,
        active_ticket_generation: int | None,
        active_ticket_nonce_digest: bytes | None,
    ) -> bytes:
        if (
            type(latch_reference) is not weakref.ReferenceType
            or type(instance_nonce) is not bytes
            or type(latched) is not bool
            or type(writes_accepted) is not bool
            or type(state_nonce) is not bytes
        ):
            raise fail_closed()
        reason_bytes = fixed_reason_bytes(reason)
        ticket_reference_bytes = (
            b"N"
            if active_ticket_reference is None
            else b"W" + integer_bytes(id(active_ticket_reference))
        )
        parts = (
            _DRIFT_CELL_TYPE_TAG,
            integer_bytes(latch_object_id),
            integer_bytes(id(latch_reference)),
            instance_nonce,
            integer_bytes(pid),
            b"\x01" if latched else b"\x00",
            reason_bytes,
            optional_text(subject_digest),
            integer_bytes(generation),
            b"\x01" if writes_accepted else b"\x00",
            state_nonce,
            ticket_reference_bytes,
            optional_integer_bytes(active_ticket_object_id),
            optional_integer_bytes(active_ticket_generation),
            optional_bytes(active_ticket_nonce_digest),
        )
        body = b"".join(framed(part) for part in parts)
        return hmac.new(seal_key, body, hashlib.sha256).digest()

    def make_cell(
        *,
        latch_object_id: int,
        latch_reference: weakref.ReferenceType[Any],
        instance_nonce: bytes,
        pid: int,
        latched: bool,
        reason: WorkspaceStateDriftReason | None,
        subject_digest: str | None,
        generation: int,
        writes_accepted: bool,
        active_ticket_reference: (
            weakref.ReferenceType[WorkspaceStateRecoveryTicket] | None
        ) = None,
        active_ticket_object_id: int | None = None,
        active_ticket_generation: int | None = None,
        active_ticket_nonce_digest: bytes | None = None,
    ) -> _DriftCell:
        state_nonce = fresh_nonce()
        seal = seal_values(
            latch_object_id=latch_object_id,
            latch_reference=latch_reference,
            instance_nonce=instance_nonce,
            pid=pid,
            latched=latched,
            reason=reason,
            subject_digest=subject_digest,
            generation=generation,
            writes_accepted=writes_accepted,
            state_nonce=state_nonce,
            active_ticket_reference=active_ticket_reference,
            active_ticket_object_id=active_ticket_object_id,
            active_ticket_generation=active_ticket_generation,
            active_ticket_nonce_digest=active_ticket_nonce_digest,
        )
        return _DriftCell(
            latch_object_id=latch_object_id,
            latch_reference=latch_reference,
            instance_nonce=instance_nonce,
            pid=pid,
            latched=latched,
            reason=reason,
            subject_digest=subject_digest,
            generation=generation,
            writes_accepted=writes_accepted,
            state_nonce=state_nonce,
            active_ticket_reference=active_ticket_reference,
            active_ticket_object_id=active_ticket_object_id,
            active_ticket_generation=active_ticket_generation,
            active_ticket_nonce_digest=active_ticket_nonce_digest,
            seal=seal,
        )

    def make_anchor(
        *,
        object_id: int,
        entry_id: int,
        latch_reference_id: int,
        instance_nonce: bytes,
        cell_id: int,
        transition_counter: int,
        generation: int,
        state_nonce: bytes,
        cell_seal: bytes,
    ) -> tuple[object, ...]:
        if (
            type(object_id) is not int
            or object_id < 1
            or type(entry_id) is not int
            or entry_id < 1
            or type(latch_reference_id) is not int
            or latch_reference_id < 1
            or type(instance_nonce) is not bytes
            or len(instance_nonce) != _DRIFT_NONCE_SIZE
            or type(cell_id) is not int
            or cell_id < 1
            or type(transition_counter) is not int
            or transition_counter < 0
            or type(generation) is not int
            or generation < 0
            or type(state_nonce) is not bytes
            or len(state_nonce) != _DRIFT_NONCE_SIZE
            or type(cell_seal) is not bytes
            or len(cell_seal) != _DRIFT_NONCE_SIZE
        ):
            raise fail_closed()
        body = b"".join(
            framed(part)
            for part in (
                _DRIFT_ANCHOR_TYPE_TAG,
                anchor_lane_nonce,
                integer_bytes(object_id),
                integer_bytes(entry_id),
                integer_bytes(latch_reference_id),
                instance_nonce,
                integer_bytes(cell_id),
                integer_bytes(transition_counter),
                integer_bytes(generation),
                state_nonce,
                cell_seal,
            )
        )
        anchor_seal = hmac.new(seal_key, body, hashlib.sha256).digest()
        return (
            _DRIFT_ANCHOR_TYPE_TAG,
            object_id,
            entry_id,
            latch_reference_id,
            instance_nonce,
            cell_id,
            transition_counter,
            generation,
            state_nonce,
            cell_seal,
            anchor_seal,
        )

    def anchor_layout_is_exact(anchor: object) -> bool:
        return (
            type(anchor) is tuple
            and len(anchor) == 11
            and type(anchor[0]) is bytes
            and type(anchor[1]) is int
            and type(anchor[2]) is int
            and type(anchor[3]) is int
            and type(anchor[4]) is bytes
            and type(anchor[5]) is int
            and type(anchor[6]) is int
            and type(anchor[7]) is int
            and type(anchor[8]) is bytes
            and type(anchor[9]) is bytes
            and type(anchor[10]) is bytes
        )

    def pair_is_valid(
        latch: WorkspaceStateDriftLatch,
        object_id: int,
        entry: object,
        anchor: object,
    ) -> _VerifiedDriftCapture | None:
        if (
            type(latch) is not WorkspaceStateDriftLatch
            or type(object_id) is not int
            or object_id != id(latch)
            or type(entry) is not _DriftEntry
            or not anchor_layout_is_exact(anchor)
        ):
            return None
        assert type(anchor) is tuple
        try:
            latch_reference = entry.latch_reference
            instance_nonce = entry.instance_nonce
            cell = entry.current
        except (AttributeError, RuntimeError, TypeError):
            return None
        if (
            type(latch_reference) is not weakref.ReferenceType
            or latch_reference() is not latch
            or type(instance_nonce) is not bytes
            or len(instance_nonce) != _DRIFT_NONCE_SIZE
            or type(cell) is not _DriftCell
        ):
            return None
        try:
            cell_latch_object_id = cell.latch_object_id
            cell_latch_reference = cell.latch_reference
            cell_instance_nonce = cell.instance_nonce
            cell_pid = cell.pid
            cell_latched = cell.latched
            cell_reason = cell.reason
            cell_subject_digest = cell.subject_digest
            cell_generation = cell.generation
            cell_writes_accepted = cell.writes_accepted
            cell_state_nonce = cell.state_nonce
            active_ticket_reference = cell.active_ticket_reference
            active_ticket_object_id = cell.active_ticket_object_id
            active_ticket_generation = cell.active_ticket_generation
            active_ticket_nonce_digest = cell.active_ticket_nonce_digest
            cell_seal = cell.seal
            transition_counter = anchor[6]
        except (AttributeError, RuntimeError, TypeError):
            return None
        if (
            type(cell_latch_object_id) is not int
            or cell_latch_object_id != object_id
            or cell_latch_reference is not latch_reference
            or type(cell_instance_nonce) is not bytes
            or len(cell_instance_nonce) != _DRIFT_NONCE_SIZE
            or not hmac.compare_digest(cell_instance_nonce, instance_nonce)
            or type(cell_pid) is not int
            or cell_pid < 1
            or type(cell_latched) is not bool
            or type(cell_generation) is not int
            or cell_generation < 0
            or type(cell_writes_accepted) is not bool
            or type(cell_state_nonce) is not bytes
            or len(cell_state_nonce) != _DRIFT_NONCE_SIZE
            or type(cell_seal) is not bytes
            or len(cell_seal) != _DRIFT_NONCE_SIZE
            or type(transition_counter) is not int
            or transition_counter < 0
        ):
            return None
        if cell_latched:
            if type(cell_reason) is not WorkspaceStateDriftReason:
                return None
        elif cell_reason is not None or cell_subject_digest is not None:
            return None
        if cell_subject_digest is not None and (
            type(cell_subject_digest) is not str
            or not _HEX_DIGEST_RE.fullmatch(cell_subject_digest)
        ):
            return None
        if (
            cell_reason is WorkspaceStateDriftReason.PROCESS_CHANGED
            and cell_subject_digest is not None
        ):
            return None
        ticket_fields = (
            active_ticket_reference,
            active_ticket_object_id,
            active_ticket_generation,
            active_ticket_nonce_digest,
        )
        active_ticket: WorkspaceStateRecoveryTicket | None = None
        if not all(item is None for item in ticket_fields):
            if (
                type(active_ticket_reference) is not weakref.ReferenceType
                or type(active_ticket_object_id) is not int
                or active_ticket_object_id < 1
                or type(active_ticket_generation) is not int
                or active_ticket_generation != cell_generation
                or type(active_ticket_nonce_digest) is not bytes
                or len(active_ticket_nonce_digest) != _DRIFT_NONCE_SIZE
                or not cell_latched
                or cell_writes_accepted
            ):
                return None
            active_ticket = active_ticket_reference()
            if active_ticket is not None and (
                type(active_ticket) is not WorkspaceStateRecoveryTicket
                or id(active_ticket) != active_ticket_object_id
            ):
                return None
        try:
            expected_cell_seal = seal_values(
                latch_object_id=cell_latch_object_id,
                latch_reference=cell_latch_reference,
                instance_nonce=cell_instance_nonce,
                pid=cell_pid,
                latched=cell_latched,
                reason=cell_reason,
                subject_digest=cell_subject_digest,
                generation=cell_generation,
                writes_accepted=cell_writes_accepted,
                state_nonce=cell_state_nonce,
                active_ticket_reference=active_ticket_reference,
                active_ticket_object_id=active_ticket_object_id,
                active_ticket_generation=active_ticket_generation,
                active_ticket_nonce_digest=active_ticket_nonce_digest,
            )
            expected_anchor = make_anchor(
                object_id=object_id,
                entry_id=id(entry),
                latch_reference_id=id(latch_reference),
                instance_nonce=instance_nonce,
                cell_id=id(cell),
                transition_counter=transition_counter,
                generation=cell_generation,
                state_nonce=cell_state_nonce,
                cell_seal=cell_seal,
            )
        except (
            AttributeError,
            TypeError,
            ValueError,
            UnicodeError,
            WorkspaceStateError,
        ):
            return None
        if (
            not hmac.compare_digest(cell_seal, expected_cell_seal)
            or anchor[:-1] != expected_anchor[:-1]
            or not hmac.compare_digest(anchor[-1], expected_anchor[-1])
        ):
            return None
        return _VerifiedDriftCapture(
            entry=entry,
            anchor=anchor,
            latch_reference=latch_reference,
            instance_nonce=instance_nonce,
            cell=cell,
            transition_counter=transition_counter,
            pid=cell_pid,
            latched=cell_latched,
            reason=cell_reason,
            subject_digest=cell_subject_digest,
            generation=cell_generation,
            writes_accepted=cell_writes_accepted,
            state_nonce=cell_state_nonce,
            active_ticket_reference=active_ticket_reference,
            active_ticket=active_ticket,
            active_ticket_object_id=active_ticket_object_id,
            active_ticket_generation=active_ticket_generation,
            active_ticket_nonce_digest=active_ticket_nonce_digest,
            cell_seal=cell_seal,
        )

    def replace_entry_locked(
        latch: WorkspaceStateDriftLatch,
        expected: _VerifiedDriftCapture,
        next_cell: _DriftCell,
    ) -> _VerifiedDriftCapture:
        object_id = id(latch)
        current_entry = entries.get(object_id)
        current_anchor = anchors.get(object_id)
        try:
            current_cell = current_entry.current
        except (AttributeError, RuntimeError, TypeError):
            raise fail_closed() from None
        if (
            type(expected) is not _VerifiedDriftCapture
            or type(next_cell) is not _DriftCell
            or current_entry is not expected.entry
            or current_anchor is not expected.anchor
            or current_cell is not expected.cell
        ):
            raise fail_closed()
        next_entry = _DriftEntry(
            latch_reference=expected.latch_reference,
            instance_nonce=expected.instance_nonce,
            current=next_cell,
        )
        next_anchor = make_anchor(
            object_id=object_id,
            entry_id=id(next_entry),
            latch_reference_id=id(expected.latch_reference),
            instance_nonce=expected.instance_nonce,
            cell_id=id(next_cell),
            transition_counter=expected.transition_counter + 1,
            generation=next_cell.generation,
            state_nonce=next_cell.state_nonce,
            cell_seal=next_cell.seal,
        )
        next_capture = pair_is_valid(latch, object_id, next_entry, next_anchor)
        if next_capture is None:
            raise fail_closed()
        entries[object_id] = next_entry
        anchors[object_id] = next_anchor
        return next_capture

    def transition_locked(
        latch: WorkspaceStateDriftLatch,
        expected: _VerifiedDriftCapture,
        *,
        pid: int,
        latched: bool,
        reason: WorkspaceStateDriftReason | None,
        subject_digest: str | None,
        generation: int,
        writes_accepted: bool,
        active_ticket_reference: (
            weakref.ReferenceType[WorkspaceStateRecoveryTicket] | None
        ) = None,
        active_ticket_object_id: int | None = None,
        active_ticket_generation: int | None = None,
        active_ticket_nonce_digest: bytes | None = None,
    ) -> _VerifiedDriftCapture:
        next_cell = make_cell(
            latch_object_id=id(latch),
            latch_reference=expected.latch_reference,
            instance_nonce=expected.instance_nonce,
            pid=pid,
            latched=latched,
            reason=reason,
            subject_digest=subject_digest,
            generation=generation,
            writes_accepted=writes_accepted,
            active_ticket_reference=active_ticket_reference,
            active_ticket_object_id=active_ticket_object_id,
            active_ticket_generation=active_ticket_generation,
            active_ticket_nonce_digest=active_ticket_nonce_digest,
        )
        return replace_entry_locked(latch, expected, next_cell)

    def verified_entry_locked(
        latch: WorkspaceStateDriftLatch,
    ) -> _VerifiedDriftCapture:
        object_id = id(latch)
        entry = entries.get(object_id)
        anchor = anchors.get(object_id)
        capture = pair_is_valid(latch, object_id, entry, anchor)
        if capture is None:
            raise fail_closed()
        pid = current_pid()
        if capture.pid != pid:
            capture = transition_locked(
                latch,
                capture,
                pid=pid,
                latched=True,
                reason=WorkspaceStateDriftReason.PROCESS_CHANGED,
                subject_digest=None,
                generation=capture.generation + 1,
                writes_accepted=False,
            )
        return capture

    def public_snapshot(
        capture: _VerifiedDriftCapture,
    ) -> WorkspaceStateDriftSnapshot:
        return WorkspaceStateDriftSnapshot(
            latched=capture.latched,
            reason=capture.reason,
            subject_digest=capture.subject_digest,
            generation=capture.generation,
            writes_accepted=capture.writes_accepted,
        )

    def register(latch: WorkspaceStateDriftLatch) -> None:
        if type(latch) is not WorkspaceStateDriftLatch:
            raise fail_closed()
        object_id = id(latch)
        with guard:
            existing = entries.get(object_id)
            existing_anchor = anchors.get(object_id)
            if existing is not None or existing_anchor is not None:
                if (
                    pair_is_valid(
                        latch,
                        object_id,
                        existing,
                        existing_anchor,
                    )
                    is not None
                ):
                    return
                raise fail_closed()
            pid = current_pid()
            instance_nonce = fresh_nonce()

            def discard(
                reference: weakref.ReferenceType[WorkspaceStateDriftLatch],
                *,
                registered_object_id: int = object_id,
            ) -> None:
                with guard:
                    del reference
                    entries.pop(registered_object_id, None)
                    anchors.pop(registered_object_id, None)

            reference = weakref.ref(latch, discard)
            cell = make_cell(
                latch_object_id=object_id,
                latch_reference=reference,
                instance_nonce=instance_nonce,
                pid=pid,
                latched=False,
                reason=None,
                subject_digest=None,
                generation=0,
                writes_accepted=False,
            )
            entry = _DriftEntry(
                latch_reference=reference,
                instance_nonce=instance_nonce,
                current=cell,
            )
            anchor = make_anchor(
                object_id=object_id,
                entry_id=id(entry),
                latch_reference_id=id(reference),
                instance_nonce=instance_nonce,
                cell_id=id(cell),
                transition_counter=0,
                generation=cell.generation,
                state_nonce=cell.state_nonce,
                cell_seal=cell.seal,
            )
            if (
                pair_is_valid(
                    latch,
                    object_id,
                    entry,
                    anchor,
                )
                is None
            ):
                raise fail_closed()
            entries[object_id] = entry
            anchors[object_id] = anchor

    def read_latched(latch: WorkspaceStateDriftLatch) -> bool:
        with guard:
            return verified_entry_locked(latch).latched

    def read_snapshot(
        latch: WorkspaceStateDriftLatch,
    ) -> WorkspaceStateDriftSnapshot:
        with guard:
            capture = verified_entry_locked(latch)
            return public_snapshot(capture)

    def record_drift(
        latch: WorkspaceStateDriftLatch,
        *,
        reason: WorkspaceStateDriftReason,
        subject_digest: str | None,
    ) -> WorkspaceStateDriftSnapshot:
        with guard:
            previous = verified_entry_locked(latch)
            next_capture = transition_locked(
                latch,
                previous,
                pid=previous.pid,
                latched=True,
                reason=previous.reason if previous.latched else reason,
                subject_digest=(
                    previous.subject_digest if previous.latched else subject_digest
                ),
                generation=previous.generation + 1,
                writes_accepted=previous.writes_accepted,
            )
            return public_snapshot(next_capture)

    def reject_if_latched(latch: WorkspaceStateDriftLatch) -> None:
        with guard:
            capture = verified_entry_locked(latch)
            if capture.latched:
                raise fail_closed()

    def require_write(latch: WorkspaceStateDriftLatch) -> None:
        with guard:
            current = verified_entry_locked(latch)
            if current.latched:
                raise fail_closed()
            if not current.writes_accepted:
                transition_locked(
                    latch,
                    current,
                    pid=current.pid,
                    latched=False,
                    reason=None,
                    subject_digest=None,
                    generation=current.generation,
                    writes_accepted=True,
                )

    def begin_recovery(
        latch: WorkspaceStateDriftLatch,
    ) -> WorkspaceStateRecoveryTicket:
        with guard:
            current = verified_entry_locked(latch)
            if not current.latched or current.writes_accepted:
                raise _state_error(WORKSPACE_STATE_RECOVERY_STALE)
            nonce = fresh_nonce(recovery=True)
            ticket = WorkspaceStateRecoveryTicket(
                pid=current.pid,
                generation=current.generation,
                _nonce=nonce,
            )
            ticket_reference = weakref.ref(ticket)
            transition_locked(
                latch,
                current,
                pid=current.pid,
                latched=current.latched,
                reason=current.reason,
                subject_digest=current.subject_digest,
                generation=current.generation,
                writes_accepted=current.writes_accepted,
                active_ticket_reference=ticket_reference,
                active_ticket_object_id=id(ticket),
                active_ticket_generation=current.generation,
                active_ticket_nonce_digest=hashlib.sha256(nonce).digest(),
            )
            return ticket

    def recover(
        latch: WorkspaceStateDriftLatch,
        ticket: WorkspaceStateRecoveryTicket,
        *,
        checks: tuple[bool, bool, bool],
    ) -> bool:
        with guard:
            current = verified_entry_locked(latch)
            if type(ticket) is not WorkspaceStateRecoveryTicket:
                raise _state_error(WORKSPACE_STATE_RECOVERY_STALE)
            try:
                ticket_pid = ticket.pid
                ticket_generation = ticket.generation
                ticket_nonce = ticket._nonce
            except (AttributeError, TypeError):
                raise _state_error(WORKSPACE_STATE_RECOVERY_STALE) from None
            if (
                type(current.active_ticket_reference) is not weakref.ReferenceType
                or current.active_ticket is not ticket
                or type(current.active_ticket_object_id) is not int
                or current.active_ticket_object_id != id(ticket)
                or type(current.active_ticket_generation) is not int
                or current.active_ticket_generation != current.generation
                or type(current.active_ticket_nonce_digest) is not bytes
                or len(current.active_ticket_nonce_digest) != _DRIFT_NONCE_SIZE
                or type(ticket_pid) is not int
                or ticket_pid != current.pid
                or type(ticket_generation) is not int
                or ticket_generation != current.generation
                or type(ticket_nonce) is not bytes
                or len(ticket_nonce) != _DRIFT_NONCE_SIZE
                or not hmac.compare_digest(
                    hashlib.sha256(ticket_nonce).digest(),
                    current.active_ticket_nonce_digest,
                )
            ):
                raise _state_error(WORKSPACE_STATE_RECOVERY_STALE)
            if not current.latched or current.writes_accepted:
                raise _state_error(WORKSPACE_STATE_RECOVERY_STALE)
            if not all(checks):
                transition_locked(
                    latch,
                    current,
                    pid=current.pid,
                    latched=True,
                    reason=current.reason,
                    subject_digest=current.subject_digest,
                    generation=current.generation,
                    writes_accepted=False,
                )
                return False
            transition_locked(
                latch,
                current,
                pid=current.pid,
                latched=False,
                reason=None,
                subject_digest=None,
                generation=current.generation + 1,
                writes_accepted=False,
            )
            return True

    def after_fork_in_child() -> None:
        nonlocal guard
        guard = threading.RLock()
        try:
            pid = current_pid()
        except WorkspaceStateError:
            return
        with guard:
            for object_id, entry in tuple(entries.items()):
                if type(entry) is not _DriftEntry:
                    continue
                try:
                    reference = entry.latch_reference
                except (AttributeError, RuntimeError, TypeError):
                    continue
                if type(reference) is not weakref.ReferenceType:
                    continue
                latch = reference()
                if latch is None:
                    if entries.get(object_id) is entry:
                        entries.pop(object_id, None)
                        anchors.pop(object_id, None)
                    continue
                capture = pair_is_valid(
                    latch,
                    object_id,
                    entry,
                    anchors.get(object_id),
                )
                if capture is None:
                    continue
                try:
                    transition_locked(
                        latch,
                        capture,
                        pid=pid,
                        latched=True,
                        reason=WorkspaceStateDriftReason.PROCESS_CHANGED,
                        subject_digest=None,
                        generation=capture.generation + 1,
                        writes_accepted=False,
                    )
                except WorkspaceStateError:
                    continue

    return (
        register,
        read_latched,
        read_snapshot,
        record_drift,
        reject_if_latched,
        require_write,
        begin_recovery,
        recover,
        after_fork_in_child,
    )


class WorkspaceStateDriftLatch:
    """Process-local sticky no-go latch with closure-owned authority."""

    __slots__ = ("__weakref__",)

    def __init__(self) -> None:
        _DRIFT_REGISTER(self)

    def __repr__(self) -> str:
        return "WorkspaceStateDriftLatch(<redacted>)"

    def __copy__(self) -> WorkspaceStateDriftLatch:
        raise TypeError("WorkspaceStateDriftLatch cannot be copied")

    def __deepcopy__(self, memo: dict[int, object]) -> WorkspaceStateDriftLatch:
        del memo
        raise TypeError("WorkspaceStateDriftLatch cannot be copied")

    def __reduce_ex__(self, protocol: int) -> object:
        del protocol
        raise TypeError("WorkspaceStateDriftLatch cannot be serialized")

    @property
    def latched(self) -> bool:
        return _DRIFT_READ_LATCHED(self)

    def snapshot(self) -> WorkspaceStateDriftSnapshot:
        return _DRIFT_READ_SNAPSHOT(self)

    def latch(
        self,
        *,
        reason: WorkspaceStateDriftReason | str,
        subject_digest: str | None = None,
    ) -> WorkspaceStateDriftSnapshot:
        if type(reason) is WorkspaceStateDriftReason:
            normalized_reason = reason
        elif type(reason) is str:
            normalized_reason = _DRIFT_REASON_BY_VALUE.get(reason)
        else:
            normalized_reason = None
        if normalized_reason is None:
            raise ValueError("workspace state drift reason is not supported")
        if subject_digest is not None and (
            type(subject_digest) is not str
            or not _HEX_DIGEST_RE.fullmatch(subject_digest)
        ):
            raise ValueError("workspace state drift subject must be a SHA-256 digest")
        return _DRIFT_RECORD(
            self,
            reason=normalized_reason,
            subject_digest=subject_digest,
        )

    def mark_drift(
        self,
        *,
        reason: WorkspaceStateDriftReason | str,
        subject_digest: str | None = None,
    ) -> WorkspaceStateDriftSnapshot:
        """Alias with dual-writer terminology."""

        return self.latch(reason=reason, subject_digest=subject_digest)

    def raise_if_latched(self) -> None:
        """Reject a core-state write before the primary backend is called."""

        _DRIFT_REJECT_IF_LATCHED(self)

    def require_write_allowed(self) -> None:
        """Alias used by Repository wrappers before every primary write."""

        _DRIFT_REQUIRE_WRITE(self)

    def begin_recovery(self) -> WorkspaceStateRecoveryTicket:
        """Mint one process/generation-bound proof for startup recovery."""

        return _DRIFT_BEGIN_RECOVERY(self)

    def recover_if_healthy(
        self,
        ticket: WorkspaceStateRecoveryTicket,
        *,
        schema_capability_ok: bool,
        audit_head_ok: bool,
        scoped_probe_ok: bool,
    ) -> bool:
        """Clear only after startup proves every approved recovery condition."""

        checks = (
            schema_capability_ok,
            audit_head_ok,
            scoped_probe_ok,
        )
        if any(type(item) is not bool for item in checks):
            raise TypeError("workspace state recovery checks must be booleans")
        return _DRIFT_RECOVER(self, ticket, checks=checks)


(
    _DRIFT_REGISTER,
    _DRIFT_READ_LATCHED,
    _DRIFT_READ_SNAPSHOT,
    _DRIFT_RECORD,
    _DRIFT_REJECT_IF_LATCHED,
    _DRIFT_REQUIRE_WRITE,
    _DRIFT_BEGIN_RECOVERY,
    _DRIFT_RECOVER,
    _DRIFT_AFTER_FORK_IN_CHILD,
) = _build_drift_store()

WORKSPACE_STATE_DRIFT_LATCH = WorkspaceStateDriftLatch()
_AT_FORK_REGISTERED = False
_REGISTER_AT_FORK = getattr(os, "register_at_fork", None)
if _REGISTER_AT_FORK is not None:
    _REGISTER_AT_FORK(after_in_child=_DRIFT_AFTER_FORK_IN_CHILD)
    _AT_FORK_REGISTERED = True
