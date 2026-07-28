"""RunContext —— 贯穿一切的运行上下文（harness 的"血液"）。

身份在网关一次性建立且可信；LLM 永远碰不到也改不了 identity，
下游 RBAC / 行级隔离(RLS) / 审计 全部依赖它。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import threading
import unicodedata
import weakref
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, NamedTuple, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationInfo,
    field_validator,
    model_validator,
)


_CANONICAL_SCOPE_KEY_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_WORKSPACE_BINDING_FIELD_NAMES = (
    "installation_scope_id",
    "tenant_id",
    "workspace_id",
    "project_id",
    "profile_key",
    "agent_instance_id",
)
_WORKSPACE_BINDING_FIELD_SET = frozenset(_WORKSPACE_BINDING_FIELD_NAMES)
_WORKSPACE_BINDING_PRIVATE_FIELD_SET = frozenset({"_runtime_trusted"})
_WORKSPACE_BINDING_TRUST_TYPE_TAG = b"workspace-run-binding-runtime-trust-v1"
_RUN_CONTEXT_ORIGIN_TYPE_TAG = b"workspace-run-context-origin-v1"
_RUN_CONTEXT_ORIGIN_BOUND_TAG = b"bound"
_RUN_CONTEXT_ORIGIN_UNBOUND_TAG = b"unbound"
_RUN_CONTEXT_ORIGIN_UNBOUND_FINGERPRINT = hashlib.sha256(
    b"workspace-run-context-origin-unbound-v1"
).digest()
_WORKSPACE_PROJECTION_FIELDS = frozenset(
    {
        "workspace_binding",
        "installation_scope_id",
        "workspace_id",
        "profile_key",
        "agent_instance_id",
    }
)
_BOUND_SCOPE_FIELDS = _WORKSPACE_PROJECTION_FIELDS | {
    "tenant_id",
    "tenant",
    "project",
}
_BOUND_COPY_FIELDS = frozenset(
    {
        "run_id",
        "request_id",
        "trace_id",
        "thread_id",
        "channel",
        "state",
    }
)
_STATE_SCOPE_KEYS = frozenset(
    {
        "installation_scope_id",
        "tenant_id",
        "workspace_id",
        "project_id",
        "agent_instance_id",
        "workspace_binding",
    }
)
_WORKSPACE_BINDING_METRIC_STAGES = frozenset(
    {
        "resolve",
        "context",
        "session_gate",
        "model_gate",
        "tool_gate",
        "subagent",
    }
)
_WORKSPACE_BINDING_METRIC_REASONS = {
    "WORKSPACE_BINDING_REQUIRED": "required",
    "WORKSPACE_BINDING_UNTRUSTED": "untrusted",
    "WORKSPACE_BINDING_MISMATCH": "mismatch",
    "WORKSPACE_BINDING_IMMUTABLE": "immutable",
    "WORKSPACE_BINDING_STATE_SHADOWED": "state_shadowed",
    "WORKSPACE_BINDING_ARGUMENT_FORBIDDEN": "argument_forbidden",
}
_WORKSPACE_BINDING_STATE_KEY_CLASSES = frozenset({"scope", "profile"})
_WORKSPACE_BINDING_ERROR_MESSAGES = MappingProxyType(
    {
        "WORKSPACE_BINDING_REQUIRED": ("A trusted Workspace run binding is required"),
        "WORKSPACE_BINDING_UNTRUSTED": (
            "Workspace run binding authority is unavailable"
        ),
        "WORKSPACE_BINDING_MISMATCH": (
            "Workspace run binding does not match trusted scope"
        ),
        "WORKSPACE_BINDING_IMMUTABLE": "Workspace run binding is immutable",
        "WORKSPACE_BINDING_STATE_SHADOWED": (
            "Runtime state conflicts with trusted Workspace scope"
        ),
        "WORKSPACE_BINDING_ARGUMENT_FORBIDDEN": (
            "Workspace scope arguments are not allowed"
        ),
    }
)
_WORKSPACE_BINDING_ERROR_FALLBACK = "WORKSPACE_BINDING_UNTRUSTED"
_WORKSPACE_BINDING_ERROR_LOCKED_ATTRIBUTES = frozenset(
    {"code", "message", "key_class", "args"}
)


def _workspace_scope_text_bytes(
    value: object,
    field_name: str,
) -> bytes:
    """Validate one exact canonical scope value and return strict UTF-8."""

    if type(value) is not str:
        raise ValueError("workspace binding values must be strings")
    if not value or value != value.strip():
        raise ValueError("workspace binding values must be non-empty canonical text")
    maximum = 64 if field_name in {"project_id", "profile_key"} else 256
    if len(value) > maximum:
        raise ValueError("workspace binding value exceeds its maximum length")
    if any(unicodedata.category(char).startswith("C") for char in value):
        raise ValueError("workspace binding values must not contain control characters")
    if field_name in {
        "project_id",
        "profile_key",
    } and not _CANONICAL_SCOPE_KEY_RE.fullmatch(value):
        raise ValueError("workspace binding project/profile keys are not canonical")
    try:
        return value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise ValueError("workspace binding values must be valid UTF-8 text") from exc


def _workspace_scope_matches(
    value: object,
    *,
    field_name: str,
    expected: bytes,
) -> bool:
    """Compare only internally-created bytes; never attacker equality."""

    try:
        observed = _workspace_scope_text_bytes(value, field_name)
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(observed, expected)


@dataclass(frozen=True, slots=True, repr=False)
class _WorkspaceBindingErrorRecord:
    reference: weakref.ReferenceType[Any]
    code: str
    key_class: str | None
    nonce: bytes
    seal: bytes

    def __repr__(self) -> str:
        return "WorkspaceBindingErrorRecord(<redacted>)"


def _build_workspace_binding_error_identity_registry():
    # Error weakref callbacks may run synchronously while resolve allocates.
    # Reentrancy prevents same-thread cleanup from self-deadlocking.
    lock = threading.RLock()
    records: dict[int, _WorkspaceBindingErrorRecord] = {}
    anchors: dict[int, tuple[object, ...]] = {}
    seal_key = os.urandom(32)
    type_tag = b"workspace-binding-error-registry-v1"

    def sealed(
        *,
        domain: bytes,
        object_id: int,
        reference_id: int,
        record_id: int | None,
        code: str,
        key_class: str | None,
        nonce: bytes,
        record_seal: bytes | None,
    ) -> bytes | None:
        if (
            type(domain) is not bytes
            or type(object_id) is not int
            or object_id < 1
            or type(reference_id) is not int
            or reference_id < 1
            or (record_id is not None and (type(record_id) is not int or record_id < 1))
            or type(code) is not str
            or code not in _WORKSPACE_BINDING_ERROR_MESSAGES
            or (
                key_class is not None
                and (
                    type(key_class) is not str
                    or key_class not in _WORKSPACE_BINDING_STATE_KEY_CLASSES
                )
            )
            or type(nonce) is not bytes
            or len(nonce) != 32
            or (
                record_seal is not None
                and (type(record_seal) is not bytes or len(record_seal) != 32)
            )
        ):
            return None
        body = bytearray()
        for tag, value in (
            (b"registry", type_tag),
            (b"domain", domain),
            (b"object-id", object_id.to_bytes(16, "big")),
            (b"reference-id", reference_id.to_bytes(16, "big")),
            (
                b"record-id",
                b"" if record_id is None else record_id.to_bytes(16, "big"),
            ),
            (b"code", code.encode("ascii")),
            (
                b"key-class",
                b"\x00" if key_class is None else b"\x01" + key_class.encode("ascii"),
            ),
            (b"nonce", nonce),
            (b"record-seal", b"" if record_seal is None else record_seal),
        ):
            body.extend(len(tag).to_bytes(4, "big"))
            body.extend(tag)
            body.extend(len(value).to_bytes(4, "big"))
            body.extend(value)
        return hmac.digest(seal_key, bytes(body), "sha256")

    def register(
        error: WorkspaceBindingError,
        *,
        code: str,
        key_class: str | None,
    ) -> None:
        if type(error) is not WorkspaceBindingError:
            raise TypeError("workspace binding error type is not supported")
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
                    and anchor[1] is reference
                ):
                    anchors.pop(registered_object_id, None)
                record = records.get(registered_object_id)
                if (
                    type(record) is _WorkspaceBindingErrorRecord
                    and record.reference is reference
                ):
                    records.pop(registered_object_id, None)

        reference = weakref.ref(error, discard)
        nonce = os.urandom(32)
        record_seal = sealed(
            domain=b"record",
            object_id=object_id,
            reference_id=id(reference),
            record_id=None,
            code=code,
            key_class=key_class,
            nonce=nonce,
            record_seal=None,
        )
        if record_seal is None:
            raise RuntimeError("workspace binding error authority is unavailable")
        record = _WorkspaceBindingErrorRecord(
            reference=reference,
            code=code,
            key_class=key_class,
            nonce=nonce,
            seal=record_seal,
        )
        anchor_seal = sealed(
            domain=b"anchor",
            object_id=object_id,
            reference_id=id(reference),
            record_id=id(record),
            code=code,
            key_class=key_class,
            nonce=nonce,
            record_seal=record_seal,
        )
        if anchor_seal is None:
            raise RuntimeError("workspace binding error authority is unavailable")
        with lock:
            if object_id in records or object_id in anchors:
                raise ValueError(
                    "workspace binding error identity is already registered"
                )
            records[object_id] = record
            anchors[object_id] = (
                record,
                reference,
                object_id,
                code,
                key_class,
                nonce,
                record_seal,
                anchor_seal,
            )

    def resolve(
        error: object,
    ) -> tuple[str, str | None]:
        if type(error) is not WorkspaceBindingError:
            return _WORKSPACE_BINDING_ERROR_FALLBACK, None
        object_id = id(error)
        with lock:
            record = records.get(object_id)
            anchor = anchors.get(object_id)
            record_captured = False
            record_reference: object = None
            record_code = ""
            record_key_class: str | None = None
            record_nonce = b""
            record_seal = b""
            if type(record) is _WorkspaceBindingErrorRecord:
                try:
                    record_reference = record.reference
                    record_code = record.code
                    record_key_class = record.key_class
                    record_nonce = record.nonce
                    record_seal = record.seal
                    record_captured = True
                except (AttributeError, TypeError):
                    record_captured = False
            valid = (
                record_captured
                and type(anchor) is tuple
                and len(anchor) == 8
                and anchor[0] is record
                and type(anchor[1]) is weakref.ReferenceType
                and anchor[1] is record_reference
                and type(anchor[2]) is int
                and anchor[2] == object_id
                and type(anchor[3]) is str
                and anchor[3] in _WORKSPACE_BINDING_ERROR_MESSAGES
                and (
                    anchor[4] is None
                    or (
                        type(anchor[4]) is str
                        and anchor[4] in _WORKSPACE_BINDING_STATE_KEY_CLASSES
                    )
                )
                and type(anchor[5]) is bytes
                and len(anchor[5]) == 32
                and type(anchor[6]) is bytes
                and len(anchor[6]) == 32
                and type(anchor[7]) is bytes
                and len(anchor[7]) == 32
                and type(record_reference) is weakref.ReferenceType
                and record_reference() is error
                and type(record_code) is str
                and record_code in _WORKSPACE_BINDING_ERROR_MESSAGES
                and record_code == anchor[3]
                and (
                    record_key_class is None
                    or (
                        type(record_key_class) is str
                        and record_key_class in _WORKSPACE_BINDING_STATE_KEY_CLASSES
                    )
                )
                and record_key_class == anchor[4]
                and type(record_nonce) is bytes
                and len(record_nonce) == 32
                and hmac.compare_digest(record_nonce, anchor[5])
                and type(record_seal) is bytes
                and len(record_seal) == 32
                and hmac.compare_digest(record_seal, anchor[6])
            )
            if valid:
                expected_record_seal = sealed(
                    domain=b"record",
                    object_id=object_id,
                    reference_id=id(record_reference),
                    record_id=None,
                    code=record_code,
                    key_class=record_key_class,
                    nonce=record_nonce,
                    record_seal=None,
                )
                expected_anchor_seal = sealed(
                    domain=b"anchor",
                    object_id=object_id,
                    reference_id=id(record_reference),
                    record_id=id(record),
                    code=record_code,
                    key_class=record_key_class,
                    nonce=record_nonce,
                    record_seal=record_seal,
                )
                valid = (
                    type(expected_record_seal) is bytes
                    and hmac.compare_digest(record_seal, expected_record_seal)
                    and type(expected_anchor_seal) is bytes
                    and hmac.compare_digest(anchor[7], expected_anchor_seal)
                )
            if valid:
                return record_code, record_key_class
            anchors.pop(object_id, None)
            if records.get(object_id) is record:
                records.pop(object_id, None)
        return _WORKSPACE_BINDING_ERROR_FALLBACK, None

    return register, resolve


(
    _register_workspace_binding_error,
    _resolve_workspace_binding_error,
) = _build_workspace_binding_error_identity_registry()


class WorkspaceBindingError(RuntimeError):
    """Stable, registry-backed failure raised by the trusted binding boundary."""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        raise TypeError("WorkspaceBindingError cannot be subclassed")

    def __init__(
        self,
        code: str,
        message: str,
        *,
        key_class: str | None = None,
    ) -> None:
        if (
            type(code) is not str
            or code not in _WORKSPACE_BINDING_ERROR_MESSAGES
            or type(message) is not str
            or not message
            or (
                key_class is not None
                and (
                    type(key_class) is not str
                    or key_class not in _WORKSPACE_BINDING_STATE_KEY_CLASSES
                )
            )
        ):
            raise ValueError("workspace binding error contract is invalid")
        canonical_message = _WORKSPACE_BINDING_ERROR_MESSAGES[code]
        _register_workspace_binding_error(
            self,
            code=code,
            key_class=key_class,
        )
        super().__init__(canonical_message)

    @property
    def code(self) -> str:
        return _resolve_workspace_binding_error(self)[0]

    @property
    def message(self) -> str:
        code, _ = _resolve_workspace_binding_error(self)
        return _WORKSPACE_BINDING_ERROR_MESSAGES[code]

    @property
    def key_class(self) -> str | None:
        return _resolve_workspace_binding_error(self)[1]

    def __setattr__(self, name: str, value: Any) -> None:
        if name in _WORKSPACE_BINDING_ERROR_LOCKED_ATTRIBUTES:
            raise AttributeError("workspace binding errors are immutable")
        super().__setattr__(name, value)

    def __str__(self) -> str:
        return self.message

    def __repr__(self) -> str:
        return f"WorkspaceBindingError(code={self.code!r})"


_WORKSPACE_BINDING_METRICS_LOCK = threading.Lock()
_WORKSPACE_BINDING_REJECTION_COUNTS: Counter[tuple[str, str]] = Counter()
_WORKSPACE_BINDING_STATE_SHADOW_COUNTS: Counter[str] = Counter()


def record_workspace_binding_rejection(
    *,
    stage: str,
    code: str,
    key_class: str | None = None,
) -> None:
    """Record only fixed low-cardinality labels, never scope values or IDs."""

    if stage not in _WORKSPACE_BINDING_METRIC_STAGES:
        raise ValueError("workspace binding metric stage is not supported")
    reason = _WORKSPACE_BINDING_METRIC_REASONS.get(code, "other")
    if key_class is not None and key_class not in _WORKSPACE_BINDING_STATE_KEY_CLASSES:
        raise ValueError("workspace binding metric key class is not supported")
    with _WORKSPACE_BINDING_METRICS_LOCK:
        _WORKSPACE_BINDING_REJECTION_COUNTS[(stage, reason)] += 1
        if code == "WORKSPACE_BINDING_STATE_SHADOWED" and key_class is not None:
            _WORKSPACE_BINDING_STATE_SHADOW_COUNTS[key_class] += 1


def workspace_binding_metrics_snapshot() -> tuple[
    dict[tuple[str, str], int], dict[str, int]
]:
    """Return detached metric counters for the Prometheus endpoint."""

    with _WORKSPACE_BINDING_METRICS_LOCK:
        return (
            dict(_WORKSPACE_BINDING_REJECTION_COUNTS),
            dict(_WORKSPACE_BINDING_STATE_SHADOW_COUNTS),
        )


class WorkspaceRunBinding(BaseModel):
    """Immutable six-field locator whose runtime trust is process-local.

    Ordinary construction validates only the shape. Runtime trust is recorded
    by object identity outside the Pydantic object, exclusively through
    ``_trusted_workspace_run_binding`` after Workspace Control has validated
    the live aggregate. It is never serialized or copied with model state.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    installation_scope_id: str
    tenant_id: str
    workspace_id: str
    project_id: str
    profile_key: str
    agent_instance_id: str

    _runtime_trusted: bool = PrivateAttr(default=False)

    @field_validator("*")
    @classmethod
    def _validate_scope_value(
        cls,
        value: str,
        info: ValidationInfo,
    ) -> str:
        _workspace_scope_text_bytes(value, str(info.field_name))
        return value

    @property
    def runtime_trusted(self) -> bool:
        """Return process-local trust without exposing it in model fields."""

        return _is_runtime_trusted_binding(self)

    def model_copy(
        self,
        *,
        update: Mapping[str, Any] | None = None,
        deep: bool = False,
    ) -> Self:
        if type(deep) is not bool or deep:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_IMMUTABLE",
                "Workspace run bindings cannot be deep-copied",
            )
        if update is not None and type(update) is not dict:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_IMMUTABLE",
                "Workspace run bindings require an exact update mapping",
            )
        if update:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_IMMUTABLE",
                "Workspace run bindings cannot be updated",
            )
        snapshot = _validated_workspace_binding_snapshot(self)
        if snapshot is None:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_UNTRUSTED",
                "Workspace run binding must be revalidated by runtime authority",
            )
        return _trusted_workspace_run_binding_from_snapshot(snapshot)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in {"_runtime_trusted", "__pydantic_private__"}:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_IMMUTABLE",
                "Workspace run binding trust cannot be reassigned",
            )
        if name in type(self).model_fields and name in getattr(self, "__dict__", {}):
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_IMMUTABLE",
                "Workspace run bindings cannot be reassigned",
            )
        super().__setattr__(name, value)

    def __repr__(self) -> str:
        return "WorkspaceRunBinding(<redacted>)"

    def __str__(self) -> str:
        return "WorkspaceRunBinding(<redacted>)"


@dataclass(frozen=True, slots=True, repr=False)
class _WorkspaceBindingSnapshot:
    field_texts: tuple[str, ...]
    field_bytes: tuple[bytes, ...]
    fingerprint: bytes

    def __repr__(self) -> str:
        return "WorkspaceBindingSnapshot(<redacted>)"


@dataclass(frozen=True, slots=True, repr=False)
class _WorkspaceBindingTrustRecord:
    pid: int
    reference: weakref.ReferenceType[WorkspaceRunBinding]
    type_tag: bytes
    fingerprint: bytes
    nonce: bytes
    seal: bytes

    def __repr__(self) -> str:
        return "WorkspaceBindingTrustRecord(<redacted>)"


def _append_fingerprint_frame(
    buffer: bytearray,
    tag: bytes,
    value: bytes,
) -> None:
    buffer.extend(len(tag).to_bytes(4, "big"))
    buffer.extend(tag)
    buffer.extend(len(value).to_bytes(4, "big"))
    buffer.extend(value)


def _identity_bytes(value: int) -> bytes:
    size = max(1, (value.bit_length() + 7) // 8)
    return value.to_bytes(size, "big")


def _workspace_binding_public_values(
    binding: object,
) -> tuple[dict[str, object], tuple[str, ...], tuple[bytes, ...]] | None:
    """Read only the exact public six-field layout for diagnostic projection."""

    if type(binding) is not WorkspaceRunBinding:
        return None
    try:
        public_storage = object.__getattribute__(binding, "__dict__")
        if type(public_storage) is not dict:
            return None
        public_values = public_storage.copy()
    except (AttributeError, RuntimeError, TypeError):
        return None
    if (
        len(public_values) != len(_WORKSPACE_BINDING_FIELD_NAMES)
        or any(type(key) is not str for key in public_values)
        or frozenset(public_values) != _WORKSPACE_BINDING_FIELD_SET
    ):
        return None
    field_texts: list[str] = []
    field_bytes: list[bytes] = []
    try:
        for field_name in _WORKSPACE_BINDING_FIELD_NAMES:
            value = public_values[field_name]
            encoded = _workspace_scope_text_bytes(
                value,
                field_name,
            )
            field_texts.append(value)
            field_bytes.append(encoded)
    except (KeyError, RuntimeError, TypeError, ValueError):
        return None
    return public_storage, tuple(field_texts), tuple(field_bytes)


def _workspace_binding_snapshot(
    binding: object,
) -> _WorkspaceBindingSnapshot | None:
    """Return an exact-layout, type-safe snapshot without coercion."""

    public_values = _workspace_binding_public_values(binding)
    if public_values is None:
        return None
    public_storage, field_texts, field_bytes = public_values
    try:
        private_storage = object.__getattribute__(
            binding,
            "__pydantic_private__",
        )
        extra_storage = object.__getattribute__(
            binding,
            "__pydantic_extra__",
        )
        fields_set = object.__getattribute__(
            binding,
            "__pydantic_fields_set__",
        )
        if type(private_storage) is not dict or type(fields_set) is not set:
            return None
        private_values = private_storage.copy()
        field_names = fields_set.copy()
    except (AttributeError, RuntimeError, TypeError):
        return None

    if (
        len(private_values) != 1
        or any(type(key) is not str for key in private_values)
        or frozenset(private_values) != _WORKSPACE_BINDING_PRIVATE_FIELD_SET
        or private_values.get("_runtime_trusted") is not False
        or extra_storage is not None
        or len(field_names) != len(_WORKSPACE_BINDING_FIELD_NAMES)
        or any(type(key) is not str for key in field_names)
        or frozenset(field_names) != _WORKSPACE_BINDING_FIELD_SET
    ):
        return None

    body = bytearray()
    _append_fingerprint_frame(
        body,
        b"type",
        _WORKSPACE_BINDING_TRUST_TYPE_TAG,
    )
    _append_fingerprint_frame(
        body,
        b"public-storage",
        _identity_bytes(id(public_storage)),
    )
    _append_fingerprint_frame(
        body,
        b"private-storage",
        _identity_bytes(id(private_storage)),
    )
    _append_fingerprint_frame(
        body,
        b"fields-set-storage",
        _identity_bytes(id(fields_set)),
    )
    _append_fingerprint_frame(
        body,
        b"field-count",
        len(_WORKSPACE_BINDING_FIELD_NAMES).to_bytes(2, "big"),
    )
    for field_name, value in zip(
        _WORKSPACE_BINDING_FIELD_NAMES,
        field_bytes,
        strict=True,
    ):
        _append_fingerprint_frame(body, field_name.encode("ascii"), value)
    fingerprint = hashlib.sha256(bytes(body)).digest()
    return _WorkspaceBindingSnapshot(
        field_texts=field_texts,
        field_bytes=field_bytes,
        fingerprint=fingerprint,
    )


_RUNTIME_TRUST_LOCK = threading.RLock()
_RUNTIME_TRUSTED_BINDINGS: dict[
    int,
    _WorkspaceBindingTrustRecord,
] = {}


def _build_runtime_binding_trust_registry():
    anchors: dict[int, tuple[object, ...]] = {}
    seal_key = os.urandom(32)

    def sealed(
        *,
        domain: bytes,
        object_id: int,
        reference_id: int,
        record_id: int | None,
        pid: int,
        fingerprint: bytes,
        nonce: bytes,
        record_seal: bytes | None,
    ) -> bytes | None:
        if (
            type(domain) is not bytes
            or type(object_id) is not int
            or object_id < 1
            or type(reference_id) is not int
            or reference_id < 1
            or (record_id is not None and (type(record_id) is not int or record_id < 1))
            or type(pid) is not int
            or pid < 1
            or type(fingerprint) is not bytes
            or len(fingerprint) != 32
            or type(nonce) is not bytes
            or len(nonce) != 32
            or (
                record_seal is not None
                and (type(record_seal) is not bytes or len(record_seal) != 32)
            )
        ):
            return None
        body = bytearray()
        for tag, value in (
            (b"registry", _WORKSPACE_BINDING_TRUST_TYPE_TAG),
            (b"domain", domain),
            (b"object-id", object_id.to_bytes(16, "big")),
            (b"reference-id", reference_id.to_bytes(16, "big")),
            (
                b"record-id",
                b"" if record_id is None else record_id.to_bytes(16, "big"),
            ),
            (b"pid", pid.to_bytes(16, "big")),
            (b"fingerprint", fingerprint),
            (b"nonce", nonce),
            (b"record-seal", b"" if record_seal is None else record_seal),
        ):
            _append_fingerprint_frame(body, tag, value)
        return hmac.digest(seal_key, bytes(body), "sha256")

    def revoke_locked(
        *,
        object_id: int,
        record: object,
    ) -> None:
        anchors.pop(object_id, None)
        # Keep a replaced view entry observable for compatibility and fault
        # injection, but it can no longer authorize without its anchor.
        if _RUNTIME_TRUSTED_BINDINGS.get(object_id) is record:
            _RUNTIME_TRUSTED_BINDINGS.pop(object_id, None)

    def validate(
        binding: object,
    ) -> _WorkspaceBindingSnapshot | None:
        """Return one exact capture only when record, seal and anchor agree."""

        snapshot = _workspace_binding_snapshot(binding)
        if snapshot is None:
            return None
        current_pid = os.getpid()
        if type(current_pid) is not int or current_pid < 1:
            return None
        object_id = id(binding)
        with _RUNTIME_TRUST_LOCK:
            record = _RUNTIME_TRUSTED_BINDINGS.get(object_id)
            anchor = anchors.get(object_id)
            valid = (
                type(record) is _WorkspaceBindingTrustRecord
                and type(anchor) is tuple
                and len(anchor) == 10
                and anchor[0] is record
                and type(anchor[1]) is weakref.ReferenceType
                and anchor[1] is record.reference
                and type(anchor[2]) is int
                and anchor[2] == object_id
                and type(anchor[3]) is int
                and anchor[3] == current_pid
                and type(anchor[4]) is bytes
                and hmac.compare_digest(
                    anchor[4],
                    _WORKSPACE_BINDING_TRUST_TYPE_TAG,
                )
                and type(anchor[5]) is bytes
                and len(anchor[5]) == 32
                and type(anchor[6]) is bytes
                and len(anchor[6]) == 32
                and type(anchor[7]) is bytes
                and len(anchor[7]) == 32
                and type(anchor[8]) is bytes
                and len(anchor[8]) == 32
                and type(anchor[9]) is int
                and anchor[9] == id(binding)
                and type(record.pid) is int
                and record.pid == current_pid
                and type(record.reference) is weakref.ReferenceType
                and record.reference() is binding
                and type(record.type_tag) is bytes
                and hmac.compare_digest(
                    record.type_tag,
                    _WORKSPACE_BINDING_TRUST_TYPE_TAG,
                )
                and type(record.fingerprint) is bytes
                and len(record.fingerprint) == 32
                and hmac.compare_digest(record.fingerprint, anchor[5])
                and hmac.compare_digest(record.fingerprint, snapshot.fingerprint)
                and type(record.nonce) is bytes
                and len(record.nonce) == 32
                and hmac.compare_digest(record.nonce, anchor[6])
                and type(record.seal) is bytes
                and len(record.seal) == 32
                and hmac.compare_digest(record.seal, anchor[7])
            )
            if valid:
                expected_record_seal = sealed(
                    domain=b"record",
                    object_id=object_id,
                    reference_id=id(record.reference),
                    record_id=None,
                    pid=record.pid,
                    fingerprint=record.fingerprint,
                    nonce=record.nonce,
                    record_seal=None,
                )
                expected_anchor_seal = sealed(
                    domain=b"anchor",
                    object_id=object_id,
                    reference_id=id(record.reference),
                    record_id=id(record),
                    pid=record.pid,
                    fingerprint=record.fingerprint,
                    nonce=record.nonce,
                    record_seal=record.seal,
                )
                valid = (
                    type(expected_record_seal) is bytes
                    and hmac.compare_digest(record.seal, expected_record_seal)
                    and type(expected_anchor_seal) is bytes
                    and hmac.compare_digest(anchor[8], expected_anchor_seal)
                )
            if valid:
                return snapshot
            revoke_locked(object_id=object_id, record=record)
        return None

    def register(
        binding: WorkspaceRunBinding,
        snapshot: _WorkspaceBindingSnapshot,
        current_pid: int,
    ) -> None:
        if (
            type(binding) is not WorkspaceRunBinding
            or type(snapshot) is not _WorkspaceBindingSnapshot
            or type(snapshot.fingerprint) is not bytes
            or len(snapshot.fingerprint) != 32
            or type(current_pid) is not int
            or current_pid < 1
        ):
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_UNTRUSTED",
                "Workspace run binding authority is unavailable",
            )
        object_id = id(binding)
        record_holder: list[_WorkspaceBindingTrustRecord] = []

        def discard(
            reference: weakref.ReferenceType[WorkspaceRunBinding],
            *,
            trusted_object_id: int = object_id,
        ) -> None:
            with _RUNTIME_TRUST_LOCK:
                anchor = anchors.get(trusted_object_id)
                if (
                    type(anchor) is tuple
                    and len(anchor) == 10
                    and anchor[1] is reference
                ):
                    anchors.pop(trusted_object_id, None)
                record = record_holder[0] if record_holder else None
                if (
                    type(record) is _WorkspaceBindingTrustRecord
                    and _RUNTIME_TRUSTED_BINDINGS.get(trusted_object_id) is record
                ):
                    _RUNTIME_TRUSTED_BINDINGS.pop(trusted_object_id, None)

        reference = weakref.ref(binding, discard)
        nonce = os.urandom(32)
        record_seal = sealed(
            domain=b"record",
            object_id=object_id,
            reference_id=id(reference),
            record_id=None,
            pid=current_pid,
            fingerprint=snapshot.fingerprint,
            nonce=nonce,
            record_seal=None,
        )
        if record_seal is None:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_UNTRUSTED",
                "Workspace run binding authority is unavailable",
            )
        record = _WorkspaceBindingTrustRecord(
            pid=current_pid,
            reference=reference,
            type_tag=_WORKSPACE_BINDING_TRUST_TYPE_TAG,
            fingerprint=snapshot.fingerprint,
            nonce=nonce,
            seal=record_seal,
        )
        record_holder.append(record)
        anchor_seal = sealed(
            domain=b"anchor",
            object_id=object_id,
            reference_id=id(reference),
            record_id=id(record),
            pid=current_pid,
            fingerprint=snapshot.fingerprint,
            nonce=nonce,
            record_seal=record_seal,
        )
        if anchor_seal is None:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_UNTRUSTED",
                "Workspace run binding authority is unavailable",
            )
        with _RUNTIME_TRUST_LOCK:
            _RUNTIME_TRUSTED_BINDINGS[object_id] = record
            anchors[object_id] = (
                record,
                reference,
                object_id,
                current_pid,
                _WORKSPACE_BINDING_TRUST_TYPE_TAG,
                snapshot.fingerprint,
                nonce,
                record_seal,
                anchor_seal,
                id(binding),
            )

    return validate, register


(
    _validated_workspace_binding_snapshot,
    _register_runtime_trusted_binding,
) = _build_runtime_binding_trust_registry()


def _is_runtime_trusted_binding(binding: object) -> bool:
    """Diagnostic wrapper; authorization consumes the validated snapshot."""

    return _validated_workspace_binding_snapshot(binding) is not None


def _trusted_workspace_run_binding(
    *,
    installation_scope_id: str,
    tenant_id: str,
    workspace_id: str,
    project_id: str,
    profile_key: str,
    agent_instance_id: str,
) -> WorkspaceRunBinding:
    """Create process-local trust from an already validated runtime aggregate.

    Production callers are intentionally limited to ``app.workspaces.bootstrap``.
    Serialized data and ordinary constructors never pass through this function.
    """

    binding = WorkspaceRunBinding(
        installation_scope_id=installation_scope_id,
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        project_id=project_id,
        profile_key=profile_key,
        agent_instance_id=agent_instance_id,
    )
    snapshot = _workspace_binding_snapshot(binding)
    current_pid = os.getpid()
    if snapshot is None or type(current_pid) is not int or current_pid < 1:
        raise WorkspaceBindingError(
            "WORKSPACE_BINDING_UNTRUSTED",
            "Workspace run binding authority is unavailable",
        )
    _register_runtime_trusted_binding(binding, snapshot, current_pid)
    return binding


def _validated_snapshot_texts(
    snapshot: object,
) -> tuple[str, str, str, str, str, str] | None:
    if type(snapshot) is not _WorkspaceBindingSnapshot:
        return None
    texts = snapshot.field_texts
    if (
        type(texts) is not tuple
        or len(texts) != len(_WORKSPACE_BINDING_FIELD_NAMES)
        or any(type(value) is not str for value in texts)
    ):
        return None
    return texts  # type: ignore[return-value]


def _trusted_workspace_run_binding_from_snapshot(
    snapshot: _WorkspaceBindingSnapshot,
) -> WorkspaceRunBinding:
    """Mint a new proof exclusively from one registry-validated capture."""

    texts = _validated_snapshot_texts(snapshot)
    if texts is None:
        raise WorkspaceBindingError(
            "WORKSPACE_BINDING_UNTRUSTED",
            "Workspace run binding authority is unavailable",
        )
    return _trusted_workspace_run_binding(
        **dict(zip(_WORKSPACE_BINDING_FIELD_NAMES, texts, strict=True)),
    )


class WorkspaceRunScopeSnapshot(NamedTuple):
    """Immutable values from one validated binding proof observation."""

    binding_proof: WorkspaceRunBinding
    installation_scope_id: str
    tenant_id: str
    workspace_id: str
    project_id: str
    profile_key: str
    agent_instance_id: str

    def __repr__(self) -> str:
        return "WorkspaceRunScopeSnapshot(<redacted>)"

    def __str__(self) -> str:
        return "WorkspaceRunScopeSnapshot(<redacted>)"


def _workspace_run_scope_snapshot(
    binding: WorkspaceRunBinding,
    snapshot: _WorkspaceBindingSnapshot,
) -> WorkspaceRunScopeSnapshot:
    texts = _validated_snapshot_texts(snapshot)
    if type(binding) is not WorkspaceRunBinding or texts is None:
        raise WorkspaceBindingError(
            "WORKSPACE_BINDING_UNTRUSTED",
            "Workspace run binding authority is unavailable",
        )
    return WorkspaceRunScopeSnapshot(binding, *texts)


def _validated_workspace_run_scope(
    binding: object,
) -> WorkspaceRunScopeSnapshot | None:
    """Return immutable values from the exact registry-matched capture."""

    snapshot = _validated_workspace_binding_snapshot(binding)
    if snapshot is None or type(binding) is not WorkspaceRunBinding:
        return None
    return _workspace_run_scope_snapshot(binding, snapshot)


class _RunContextOriginCapture(NamedTuple):
    initial_bound: bool
    binding: WorkspaceRunBinding | None


@dataclass(frozen=True, slots=True, repr=False)
class _RunContextOriginRecord:
    pid: int
    context_reference: weakref.ReferenceType[Any]
    mode_tag: bytes
    binding_reference: weakref.ReferenceType[WorkspaceRunBinding] | None
    binding_id: int
    fingerprint: bytes
    nonce: bytes
    seal: bytes

    def __repr__(self) -> str:
        return "RunContextOriginRecord(<redacted>)"


def _run_context_origin_binding_fingerprint(
    binding: object,
) -> bytes | None:
    public_values = _workspace_binding_public_values(binding)
    if public_values is None:
        return None
    public_storage, _, field_bytes = public_values
    body = bytearray()
    _append_fingerprint_frame(body, b"type", _RUN_CONTEXT_ORIGIN_TYPE_TAG)
    _append_fingerprint_frame(body, b"binding-id", _identity_bytes(id(binding)))
    _append_fingerprint_frame(
        body,
        b"public-storage-id",
        _identity_bytes(id(public_storage)),
    )
    for field_name, value in zip(
        _WORKSPACE_BINDING_FIELD_NAMES,
        field_bytes,
        strict=True,
    ):
        _append_fingerprint_frame(body, field_name.encode("ascii"), value)
    return hashlib.sha256(bytes(body)).digest()


def _build_run_context_origin_registry():
    # Weakref callbacks can run synchronously during allocations performed by
    # validation. Reentrancy prevents same-thread GC cleanup from self-deadlock.
    lock = threading.RLock()
    records: dict[int, _RunContextOriginRecord] = {}
    anchors: dict[int, tuple[object, ...]] = {}
    anchor_ids: dict[int, int] = {}
    revoked: dict[int, weakref.ReferenceType[Any]] = {}
    cleanup_queue: list[
        tuple[
            int,
            weakref.ReferenceType[Any],
            _RunContextOriginRecord | None,
        ]
    ] = []
    seal_key = os.urandom(32)

    def sealed(
        *,
        domain: bytes,
        object_id: int,
        context_reference_id: int,
        record_id: int | None,
        pid: int,
        mode_tag: bytes,
        binding_reference_id: int,
        binding_id: int,
        fingerprint: bytes,
        nonce: bytes,
        record_seal: bytes | None,
    ) -> bytes | None:
        if (
            type(domain) is not bytes
            or type(object_id) is not int
            or object_id < 1
            or type(context_reference_id) is not int
            or context_reference_id < 1
            or (record_id is not None and (type(record_id) is not int or record_id < 1))
            or type(pid) is not int
            or pid < 1
            or type(mode_tag) is not bytes
            or mode_tag
            not in {
                _RUN_CONTEXT_ORIGIN_BOUND_TAG,
                _RUN_CONTEXT_ORIGIN_UNBOUND_TAG,
            }
            or type(binding_reference_id) is not int
            or binding_reference_id < 0
            or type(binding_id) is not int
            or binding_id < 0
            or type(fingerprint) is not bytes
            or len(fingerprint) != 32
            or type(nonce) is not bytes
            or len(nonce) != 32
            or (
                record_seal is not None
                and (type(record_seal) is not bytes or len(record_seal) != 32)
            )
        ):
            return None
        body = bytearray()
        for tag, value in (
            (b"registry", _RUN_CONTEXT_ORIGIN_TYPE_TAG),
            (b"domain", domain),
            (b"object-id", object_id.to_bytes(16, "big")),
            (b"context-reference-id", context_reference_id.to_bytes(16, "big")),
            (
                b"record-id",
                b"" if record_id is None else record_id.to_bytes(16, "big"),
            ),
            (b"pid", pid.to_bytes(16, "big")),
            (b"mode", mode_tag),
            (b"binding-reference-id", binding_reference_id.to_bytes(16, "big")),
            (b"binding-id", binding_id.to_bytes(16, "big")),
            (b"fingerprint", fingerprint),
            (b"nonce", nonce),
            (b"record-seal", b"" if record_seal is None else record_seal),
        ):
            _append_fingerprint_frame(body, tag, value)
        return hmac.digest(seal_key, bytes(body), "sha256")

    def revoke_locked(
        *,
        object_id: int,
        context_reference: object,
    ) -> None:
        records.pop(object_id, None)
        anchors.pop(object_id, None)
        anchor_ids.pop(object_id, None)
        if type(context_reference) is weakref.ReferenceType:
            revoked[object_id] = context_reference

    def drain_cleanup_locked() -> None:
        while cleanup_queue:
            object_id, context_reference, record = cleanup_queue.pop()
            anchor = anchors.get(object_id)
            if (
                type(anchor) is tuple
                and len(anchor) == 12
                and anchor[1] is context_reference
            ):
                anchors.pop(object_id, None)
                anchor_ids.pop(object_id, None)
            if (
                type(record) is _RunContextOriginRecord
                and records.get(object_id) is record
            ):
                records.pop(object_id, None)
            if revoked.get(object_id) is context_reference:
                revoked.pop(object_id, None)

    def new_revocation_reference(
        context: object,
        object_id: int,
    ) -> weakref.ReferenceType[Any]:
        def discard(reference: weakref.ReferenceType[Any]) -> None:
            cleanup_queue.append((object_id, reference, None))

        return weakref.ref(context, discard)

    def validate(context: object) -> _RunContextOriginCapture | None:
        if type(context) is not RunContext:
            return None
        current_pid = os.getpid()
        if type(current_pid) is not int or current_pid < 1:
            return None
        object_id = id(context)
        with lock:
            drain_cleanup_locked()
            revoked_reference = revoked.get(object_id)
            if (
                type(revoked_reference) is weakref.ReferenceType
                and revoked_reference() is context
            ):
                return None
            record = records.get(object_id)
            anchor = anchors.get(object_id)
            anchor_id = anchor_ids.get(object_id)
            if type(record) is not _RunContextOriginRecord:
                anchor_reference = (
                    anchor[1]
                    if type(anchor) is tuple
                    and len(anchor) > 1
                    and type(anchor[1]) is weakref.ReferenceType
                    and anchor[1]() is context
                    else new_revocation_reference(context, object_id)
                )
                revoke_locked(
                    object_id=object_id,
                    context_reference=anchor_reference,
                )
                return None
            pid = record.pid
            context_reference = record.context_reference
            mode_tag = record.mode_tag
            binding_reference = record.binding_reference
            binding_id = record.binding_id
            fingerprint = record.fingerprint
            nonce = record.nonce
            record_seal = record.seal
            binding_reference_id = (
                0 if binding_reference is None else id(binding_reference)
            )
            valid = (
                type(pid) is int
                and pid == current_pid
                and type(context_reference) is weakref.ReferenceType
                and context_reference() is context
                and type(mode_tag) is bytes
                and mode_tag
                in {
                    _RUN_CONTEXT_ORIGIN_BOUND_TAG,
                    _RUN_CONTEXT_ORIGIN_UNBOUND_TAG,
                }
                and type(binding_id) is int
                and binding_id >= 0
                and type(fingerprint) is bytes
                and len(fingerprint) == 32
                and type(nonce) is bytes
                and len(nonce) == 32
                and type(record_seal) is bytes
                and len(record_seal) == 32
                and type(anchor) is tuple
                and len(anchor) == 12
                and type(anchor_id) is int
                and anchor_id == id(anchor)
                and anchor[0] is record
                and anchor[1] is context_reference
                and type(anchor[2]) is int
                and anchor[2] == object_id
                and type(anchor[3]) is int
                and anchor[3] == current_pid
                and type(anchor[4]) is bytes
                and hmac.compare_digest(
                    anchor[4],
                    _RUN_CONTEXT_ORIGIN_TYPE_TAG,
                )
                and type(anchor[5]) is bytes
                and hmac.compare_digest(anchor[5], mode_tag)
                and type(anchor[6]) is int
                and anchor[6] == binding_reference_id
                and type(anchor[7]) is int
                and anchor[7] == binding_id
                and type(anchor[8]) is bytes
                and hmac.compare_digest(anchor[8], fingerprint)
                and type(anchor[9]) is bytes
                and hmac.compare_digest(anchor[9], nonce)
                and type(anchor[10]) is bytes
                and hmac.compare_digest(anchor[10], record_seal)
                and type(anchor[11]) is bytes
                and len(anchor[11]) == 32
            )
            original_binding: WorkspaceRunBinding | None = None
            if valid and mode_tag == _RUN_CONTEXT_ORIGIN_BOUND_TAG:
                valid = (
                    type(binding_reference) is weakref.ReferenceType and binding_id > 0
                )
                if valid:
                    candidate = binding_reference()
                    valid = (
                        type(candidate) is WorkspaceRunBinding
                        and candidate is not None
                        and id(candidate) == binding_id
                    )
                    if valid:
                        original_binding = candidate
            elif valid:
                valid = (
                    binding_reference is None
                    and binding_id == 0
                    and hmac.compare_digest(
                        fingerprint,
                        _RUN_CONTEXT_ORIGIN_UNBOUND_FINGERPRINT,
                    )
                )
            if valid:
                expected_record_seal = sealed(
                    domain=b"record",
                    object_id=object_id,
                    context_reference_id=id(context_reference),
                    record_id=None,
                    pid=pid,
                    mode_tag=mode_tag,
                    binding_reference_id=binding_reference_id,
                    binding_id=binding_id,
                    fingerprint=fingerprint,
                    nonce=nonce,
                    record_seal=None,
                )
                expected_anchor_seal = sealed(
                    domain=b"anchor",
                    object_id=object_id,
                    context_reference_id=id(context_reference),
                    record_id=id(record),
                    pid=pid,
                    mode_tag=mode_tag,
                    binding_reference_id=binding_reference_id,
                    binding_id=binding_id,
                    fingerprint=fingerprint,
                    nonce=nonce,
                    record_seal=record_seal,
                )
                valid = (
                    type(expected_record_seal) is bytes
                    and hmac.compare_digest(record_seal, expected_record_seal)
                    and type(expected_anchor_seal) is bytes
                    and hmac.compare_digest(anchor[11], expected_anchor_seal)
                )
            if valid:
                return _RunContextOriginCapture(
                    mode_tag == _RUN_CONTEXT_ORIGIN_BOUND_TAG,
                    original_binding,
                )
            revocation_reference = (
                context_reference
                if type(context_reference) is weakref.ReferenceType
                and context_reference() is context
                else new_revocation_reference(context, object_id)
            )
            revoke_locked(
                object_id=object_id,
                context_reference=revocation_reference,
            )
        return None

    def register(
        context: object,
        binding: WorkspaceRunBinding | None,
    ) -> None:
        if type(context) is not RunContext or (
            binding is not None and type(binding) is not WorkspaceRunBinding
        ):
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Workspace run context origin is invalid",
            )
        object_id = id(context)
        with lock:
            drain_cleanup_locked()
            has_existing = (
                object_id in records or object_id in anchors or object_id in anchor_ids
            )
            revoked_reference = revoked.get(object_id)
            is_revoked = (
                type(revoked_reference) is weakref.ReferenceType
                and revoked_reference() is context
            )
        if is_revoked:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Workspace run context origin is unavailable",
            )
        if has_existing:
            existing = validate(context)
            if existing is not None and (
                (binding is None and not existing.initial_bound)
                or (binding is not None and existing.binding is binding)
            ):
                return
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Workspace run context origin cannot be changed",
            )

        current_pid = os.getpid()
        if type(current_pid) is not int or current_pid < 1:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Workspace run context origin is unavailable",
            )
        mode_tag = (
            _RUN_CONTEXT_ORIGIN_UNBOUND_TAG
            if binding is None
            else _RUN_CONTEXT_ORIGIN_BOUND_TAG
        )
        if binding is None:
            binding_reference = None
            binding_id = 0
            fingerprint = _RUN_CONTEXT_ORIGIN_UNBOUND_FINGERPRINT
        else:
            origin_fingerprint = _run_context_origin_binding_fingerprint(binding)
            if origin_fingerprint is None:
                raise WorkspaceBindingError(
                    "WORKSPACE_BINDING_MISMATCH",
                    "Workspace run context origin is invalid",
                )
            binding_reference = weakref.ref(binding)
            binding_id = id(binding)
            fingerprint = origin_fingerprint
        record_holder: list[_RunContextOriginRecord] = []

        def discard(
            context_reference: weakref.ReferenceType[Any],
            *,
            registered_object_id: int = object_id,
        ) -> None:
            record = record_holder[0] if record_holder else None
            cleanup_queue.append((registered_object_id, context_reference, record))

        context_reference = weakref.ref(context, discard)
        nonce = os.urandom(32)
        binding_reference_id = 0 if binding_reference is None else id(binding_reference)
        record_seal = sealed(
            domain=b"record",
            object_id=object_id,
            context_reference_id=id(context_reference),
            record_id=None,
            pid=current_pid,
            mode_tag=mode_tag,
            binding_reference_id=binding_reference_id,
            binding_id=binding_id,
            fingerprint=fingerprint,
            nonce=nonce,
            record_seal=None,
        )
        if record_seal is None:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Workspace run context origin is unavailable",
            )
        record = _RunContextOriginRecord(
            pid=current_pid,
            context_reference=context_reference,
            mode_tag=mode_tag,
            binding_reference=binding_reference,
            binding_id=binding_id,
            fingerprint=fingerprint,
            nonce=nonce,
            seal=record_seal,
        )
        record_holder.append(record)
        anchor_seal = sealed(
            domain=b"anchor",
            object_id=object_id,
            context_reference_id=id(context_reference),
            record_id=id(record),
            pid=current_pid,
            mode_tag=mode_tag,
            binding_reference_id=binding_reference_id,
            binding_id=binding_id,
            fingerprint=fingerprint,
            nonce=nonce,
            record_seal=record_seal,
        )
        if anchor_seal is None:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Workspace run context origin is unavailable",
            )
        with lock:
            drain_cleanup_locked()
            revoked_reference = revoked.get(object_id)
            if (
                object_id in records
                or object_id in anchors
                or object_id in anchor_ids
                or (
                    type(revoked_reference) is weakref.ReferenceType
                    and revoked_reference() is context
                )
            ):
                raise WorkspaceBindingError(
                    "WORKSPACE_BINDING_MISMATCH",
                    "Workspace run context origin cannot be changed",
                )
            records[object_id] = record
            anchor = (
                record,
                context_reference,
                object_id,
                current_pid,
                _RUN_CONTEXT_ORIGIN_TYPE_TAG,
                mode_tag,
                binding_reference_id,
                binding_id,
                fingerprint,
                nonce,
                record_seal,
                anchor_seal,
            )
            anchors[object_id] = anchor
            anchor_ids[object_id] = id(anchor)

    return validate, register


(
    _resolve_run_context_origin,
    _register_run_context_origin,
) = _build_run_context_origin_registry()


class Identity(BaseModel):
    user_id: str  # 企业账号 = RBAC 主体
    channel_user_id: str = ""  # 原始渠道 id = 审计留痕
    roles: list[str] = Field(default_factory=list)
    permissions: list[str] = Field(default_factory=list)
    # ★ 数据域属性（键由各项目定义，如 region/dept/密级）—— 喂 RBAC 与 RLS 谓词注入
    attrs: dict = Field(default_factory=dict)


class TenantContext(BaseModel):
    tenant_id: str = "default"
    org_id: str | None = None
    data_scope_version: str | None = None
    source: str = "default"


class RunContext(BaseModel):
    run_id: str
    thread_id: str
    identity: Identity
    request_id: str = ""
    trace_id: str = ""
    channel: str = "http"
    tenant_id: str = "default"  # 多租户基线：组织/隔离边界（由网关从身份注入）；独立部署时塌缩为单租户
    tenant: TenantContext = Field(default_factory=TenantContext)
    project: str = (
        "default"  # 由网关按请求注入；决定 Skill + grounding + 工具集 + RBAC 域
    )
    workspace_binding: WorkspaceRunBinding | None = Field(
        default=None,
        frozen=True,
    )
    installation_scope_id: str = Field(default="", frozen=True)
    workspace_id: str = Field(default="", frozen=True)
    profile_key: str = Field(default="", frozen=True)
    agent_instance_id: str = Field(default="", frozen=True)
    state: dict = Field(default_factory=dict)  # 中间件可写临时态（意图/槽位/置信度）

    def __repr__(self) -> str:
        return "RunContext(<redacted>)"

    def __str__(self) -> str:
        return "RunContext(<redacted>)"

    @model_validator(mode="before")
    @classmethod
    def _project_workspace_binding(
        cls,
        value: Any,
    ) -> Any:
        if type(value) is not dict:
            if isinstance(value, Mapping):
                raise WorkspaceBindingError(
                    "WORKSPACE_BINDING_MISMATCH",
                    "Workspace run context requires an exact mapping",
                )
            return value
        data = value.copy()
        raw_binding = data.get("workspace_binding")
        if raw_binding is None:
            return data
        if type(raw_binding) is WorkspaceRunBinding:
            binding = raw_binding
        elif type(raw_binding) is dict:
            binding = WorkspaceRunBinding.model_validate(raw_binding)
        else:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Workspace run binding input is invalid",
            )
        public_values = _workspace_binding_public_values(binding)
        texts = None if public_values is None else public_values[1]
        if texts is None:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Workspace run binding input is invalid",
            )
        binding_values = dict(zip(_WORKSPACE_BINDING_FIELD_NAMES, texts, strict=True))
        data["workspace_binding"] = binding
        for target, source in (
            ("installation_scope_id", "installation_scope_id"),
            ("workspace_id", "workspace_id"),
            ("profile_key", "profile_key"),
            ("agent_instance_id", "agent_instance_id"),
        ):
            if target not in data:
                data[target] = binding_values[source]
        return data

    def model_post_init(self, __context: Any) -> None:
        # Bound contexts must receive an explicit, authenticated TenantContext;
        # the legacy reconciliation below must never manufacture that trust.
        if self.workspace_binding is not None:
            return
        if self.tenant.tenant_id and self.tenant.tenant_id != "default":
            object.__setattr__(self, "tenant_id", self.tenant.tenant_id)
        elif self.tenant_id and self.tenant_id != self.tenant.tenant_id:
            source = self.tenant.source if self.tenant.source != "default" else "legacy"
            object.__setattr__(
                self,
                "tenant",
                self.tenant.model_copy(
                    update={"tenant_id": self.tenant_id, "source": source}
                ),
            )

    @model_validator(mode="after")
    def _validate_workspace_projection(self, info: ValidationInfo) -> Self:
        if info.mode != "python":
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Serialized run contexts cannot acquire Workspace provenance",
            )
        _register_run_context_origin(self, self.workspace_binding)
        self._assert_workspace_binding(
            require_binding=False,
            require_trust=False,
            check_state=False,
        )
        return self

    def __setattr__(self, name: str, value: Any) -> None:
        try:
            context_storage = object.__getattribute__(self, "__dict__")
        except AttributeError:
            context_storage = None
        field_exists = (
            type(context_storage) is dict
            and type(name) is str
            and name in context_storage
        )
        if name in _WORKSPACE_PROJECTION_FIELDS and field_exists:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_IMMUTABLE",
                "Workspace binding fields cannot be reassigned",
            )
        if name in {"tenant_id", "tenant", "project"} and field_exists:
            origin = _resolve_run_context_origin(self)
            if origin is None:
                raise WorkspaceBindingError(
                    "WORKSPACE_BINDING_MISMATCH",
                    "Workspace run context origin is unavailable",
                )
            if origin.initial_bound:
                raise WorkspaceBindingError(
                    "WORKSPACE_BINDING_IMMUTABLE",
                    "Workspace scope fields cannot be reassigned",
                )
        super().__setattr__(name, value)

    def model_copy(
        self,
        *,
        update: Mapping[str, Any] | None = None,
        deep: bool = False,
    ) -> Self:
        if type(deep) is not bool:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_IMMUTABLE",
                "Run context copy mode is invalid",
            )
        if update is None:
            changes: dict[str, Any] = {}
        elif type(update) is dict:
            changes = update.copy()
        else:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_IMMUTABLE",
                "Run context updates require an exact mapping",
            )
        if set(changes) & _WORKSPACE_PROJECTION_FIELDS:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_IMMUTABLE",
                "Workspace binding fields cannot be updated by copy",
            )
        source_scope = self.optional_workspace_binding()
        if source_scope is None:
            copied = super().model_copy(update=changes or None, deep=deep)
            _register_run_context_origin(copied, None)
            copied._assert_workspace_binding(
                require_binding=False,
                require_trust=True,
                check_state=True,
            )
            return copied
        binding = source_scope.binding_proof
        if deep or set(changes) - _BOUND_COPY_FIELDS:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_IMMUTABLE",
                "Bound run contexts only allow a narrow shallow derivation",
            )
        if "state" in changes and type(changes["state"]) is not dict:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Bound run context state must remain a mapping",
            )
        for field_name in _BOUND_COPY_FIELDS - {"state"}:
            if field_name in changes and type(changes[field_name]) is not str:
                raise WorkspaceBindingError(
                    "WORKSPACE_BINDING_MISMATCH",
                    "Bound run context correlation fields must remain strings",
                )
        copied = super().model_copy(update=changes or None, deep=False)
        if copied.workspace_binding is not binding:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Derived run context lost its trusted Workspace binding",
            )
        _register_run_context_origin(copied, binding)
        copied._assert_workspace_binding(
            require_binding=True,
            require_trust=True,
            check_state=True,
        )
        return copied

    def _workspace_binding_boundary(
        self,
        *,
        require_binding: bool,
        stage: str,
    ) -> WorkspaceRunScopeSnapshot | None:
        try:
            return self._assert_workspace_binding(
                require_binding=require_binding,
                require_trust=True,
                check_state=True,
            )
        except WorkspaceBindingError as exc:
            record_workspace_binding_rejection(
                stage=stage,
                code=exc.code,
                key_class=exc.key_class,
            )
            raise

    def optional_workspace_binding(
        self,
        *,
        stage: str = "context",
    ) -> WorkspaceRunScopeSnapshot | None:
        """Validate origin and return a scope only for an initially-bound run."""

        return self._workspace_binding_boundary(
            require_binding=False,
            stage=stage,
        )

    def require_workspace_binding(
        self,
        *,
        stage: str = "context",
    ) -> WorkspaceRunScopeSnapshot:
        """Return one immutable validated scope observation."""

        scope = self._workspace_binding_boundary(
            require_binding=True,
            stage=stage,
        )
        assert scope is not None
        return scope

    def derive_child(
        self,
        *,
        run_id: str,
        state: dict,
    ) -> RunContext:
        """Derive a child without accepting any scope override."""

        if type(run_id) is not str or not run_id.strip():
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Child run_id must be non-empty text",
            )
        if type(state) is not dict:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Child state must be a mapping",
            )
        parent_scope = self.optional_workspace_binding()
        child = self.model_copy(
            update={"run_id": run_id, "state": state},
            deep=False,
        )
        if parent_scope is not None:
            if child.workspace_binding is not parent_scope.binding_proof:
                raise WorkspaceBindingError(
                    "WORKSPACE_BINDING_MISMATCH",
                    "Child run context did not preserve its Workspace binding",
                )
            child_scope = child.require_workspace_binding()
            if child_scope.binding_proof is not parent_scope.binding_proof:
                raise WorkspaceBindingError(
                    "WORKSPACE_BINDING_MISMATCH",
                    "Child run context did not preserve its Workspace binding",
                )
        return child

    def _assert_workspace_binding(
        self,
        *,
        require_binding: bool,
        require_trust: bool,
        check_state: bool,
    ) -> WorkspaceRunScopeSnapshot | None:
        if any(
            type(value) is not bool
            for value in (require_binding, require_trust, check_state)
        ):
            raise TypeError("Workspace binding checks must be booleans")
        try:
            context_storage = object.__getattribute__(self, "__dict__")
            if type(context_storage) is not dict:
                raise TypeError
            context_values = context_storage.copy()
        except (AttributeError, RuntimeError, TypeError):
            context_storage = None
            context_values = None
        if type(context_values) is not dict or any(
            type(key) is not str for key in context_values
        ):
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Workspace run context storage is invalid",
            )

        origin = _resolve_run_context_origin(self)
        if origin is None:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Workspace run context origin is unavailable",
            )
        binding = context_values.get("workspace_binding")
        if origin.initial_bound:
            if binding is not origin.binding:
                raise WorkspaceBindingError(
                    "WORKSPACE_BINDING_MISMATCH",
                    "Workspace run binding origin has changed",
                )
        elif binding is not None:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "An unbound run context cannot gain Workspace authority",
            )
        if binding is None:
            projected = tuple(
                context_values.get(field_name)
                for field_name in (
                    "installation_scope_id",
                    "workspace_id",
                    "profile_key",
                    "agent_instance_id",
                )
            )
            if any(type(value) is not str for value in projected) or any(
                value != "" for value in projected
            ):
                raise WorkspaceBindingError(
                    "WORKSPACE_BINDING_MISMATCH",
                    "Workspace projections require a complete binding",
                )
            if require_binding:
                raise WorkspaceBindingError(
                    "WORKSPACE_BINDING_REQUIRED",
                    "A trusted Workspace run binding is required",
                )
            return None

        if type(binding) is not WorkspaceRunBinding:
            code = (
                "WORKSPACE_BINDING_UNTRUSTED"
                if require_trust
                else "WORKSPACE_BINDING_MISMATCH"
            )
            raise WorkspaceBindingError(
                code,
                "Workspace run binding must be revalidated by runtime authority",
            )
        if require_trust:
            snapshot = _validated_workspace_binding_snapshot(binding)
            field_texts = None if snapshot is None else snapshot.field_texts
            field_bytes = None if snapshot is None else snapshot.field_bytes
        else:
            snapshot = None
            public_values = _workspace_binding_public_values(binding)
            field_texts = None if public_values is None else public_values[1]
            field_bytes = None if public_values is None else public_values[2]
        if field_texts is None or field_bytes is None:
            code = (
                "WORKSPACE_BINDING_UNTRUSTED"
                if require_trust
                else "WORKSPACE_BINDING_MISMATCH"
            )
            raise WorkspaceBindingError(
                code,
                "Workspace run binding must be revalidated by runtime authority",
            )
        binding_bytes = dict(
            zip(
                _WORKSPACE_BINDING_FIELD_NAMES,
                field_bytes,
                strict=True,
            )
        )

        tenant = context_values.get("tenant")
        if type(tenant) is not TenantContext:
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Workspace run binding does not match its trusted context",
            )
        try:
            tenant_storage = object.__getattribute__(tenant, "__dict__")
            if type(tenant_storage) is not dict:
                raise TypeError
            tenant_values = tenant_storage.copy()
        except (AttributeError, RuntimeError, TypeError):
            tenant_values = None
        context_expectations = (
            (
                context_values.get("tenant_id"),
                "tenant_id",
                binding_bytes["tenant_id"],
            ),
            (
                context_values.get("project"),
                "project_id",
                binding_bytes["project_id"],
            ),
            (
                context_values.get("installation_scope_id"),
                "installation_scope_id",
                binding_bytes["installation_scope_id"],
            ),
            (
                context_values.get("workspace_id"),
                "workspace_id",
                binding_bytes["workspace_id"],
            ),
            (
                context_values.get("profile_key"),
                "profile_key",
                binding_bytes["profile_key"],
            ),
            (
                context_values.get("agent_instance_id"),
                "agent_instance_id",
                binding_bytes["agent_instance_id"],
            ),
        )
        if (
            type(tenant_values) is not dict
            or any(type(key) is not str for key in tenant_values)
            or not _workspace_scope_matches(
                tenant_values.get("tenant_id"),
                field_name="tenant_id",
                expected=binding_bytes["tenant_id"],
            )
            or any(
                not _workspace_scope_matches(
                    observed,
                    field_name=field_name,
                    expected=expected,
                )
                for observed, field_name, expected in context_expectations
            )
        ):
            raise WorkspaceBindingError(
                "WORKSPACE_BINDING_MISMATCH",
                "Workspace run binding does not match its trusted context",
            )
        if check_state:
            state = context_values.get("state")
            if type(state) is not dict:
                raise WorkspaceBindingError(
                    "WORKSPACE_BINDING_STATE_SHADOWED",
                    "Runtime state must be an exact mapping",
                    key_class="scope",
                )
            try:
                state_values = state.copy()
            except RuntimeError as exc:
                raise WorkspaceBindingError(
                    "WORKSPACE_BINDING_STATE_SHADOWED",
                    "Runtime state must be an exact mapping",
                    key_class="scope",
                ) from exc
            state_keys = tuple(state_values)
            if any(type(key) is not str for key in state_keys):
                raise WorkspaceBindingError(
                    "WORKSPACE_BINDING_STATE_SHADOWED",
                    "Runtime state keys must be exact strings",
                    key_class="scope",
                )
            if _STATE_SCOPE_KEYS.intersection(state_keys):
                raise WorkspaceBindingError(
                    "WORKSPACE_BINDING_STATE_SHADOWED",
                    "Runtime state must not shadow Workspace scope fields",
                    key_class="scope",
                )
            for key in ("profile_key", "agent_profile"):
                if key in state_values and not _workspace_scope_matches(
                    state_values[key],
                    field_name="profile_key",
                    expected=binding_bytes["profile_key"],
                ):
                    raise WorkspaceBindingError(
                        "WORKSPACE_BINDING_STATE_SHADOWED",
                        "Runtime profile state does not match the trusted binding",
                        key_class="profile",
                    )
        if snapshot is not None:
            return _workspace_run_scope_snapshot(binding, snapshot)
        return WorkspaceRunScopeSnapshot(binding, *field_texts)
