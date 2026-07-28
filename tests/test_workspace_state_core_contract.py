from __future__ import annotations

import copy
import gc
import hashlib
import inspect
import json
import os
import pickle
import select
import signal
import threading
import weakref
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, asdict, replace
from datetime import datetime, timedelta, timezone, tzinfo
from types import MappingProxyType

import pytest

import app.workspaces.state_scope as state_scope
from app.workspaces.state_scope import (
    RUN_EVENT_HASH_VERSION_V2,
    WORKSPACE_BINDING_MISMATCH,
    WORKSPACE_BINDING_REQUIRED,
    WORKSPACE_BINDING_UNTRUSTED,
    WORKSPACE_STATE_BACKEND_DRIFT,
    WORKSPACE_STATE_DATABASE_PATH_CONFLICT,
    WORKSPACE_STATE_ERROR_CODES,
    WORKSPACE_STATE_INTEGRITY_ERROR,
    WORKSPACE_STATE_LEGACY_AMBIGUOUS,
    WORKSPACE_STATE_LEGACY_READ_DISABLED,
    WORKSPACE_STATE_LEGACY_UNIQUE_CONFLICT,
    WORKSPACE_STATE_MULTI_WORKSPACE_DISABLED,
    WORKSPACE_STATE_NOT_FOUND,
    WORKSPACE_STATE_PARENT_MISMATCH,
    WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
    LegacyStateDomain,
    LegacyWorkspaceRead,
    WorkspaceDescriptorScope,
    WorkspaceStateAuthority,
    WorkspaceStateDriftLatch,
    WorkspaceStateDriftReason,
    WorkspaceStateError,
    _trusted_legacy_workspace_read,
    _trusted_workspace_descriptor_scope,
    _trusted_workspace_state_authority,
    binding_digest,
    binding_namespace_v2,
    canonical_run_event_v2,
    hash_run_event_v2,
    require_legacy_workspace_read,
    require_state_write_binding,
    require_workspace_descriptor_scope,
    require_workspace_state_authority,
    validate_workspace_state_binding_mode,
    workspace_state_mode,
)
from vango_harness.context import (
    WorkspaceRunBinding,
    _trusted_workspace_run_binding,
)


def _binding_values(**updates: str) -> dict[str, str]:
    values = {
        "installation_scope_id": "installation-01",
        "tenant_id": "tenant-01",
        "workspace_id": "workspace-01",
        "project_id": "crm",
        "profile_key": "crm",
        "agent_instance_id": "agent-01",
    }
    values.update(updates)
    return values


def _trusted_binding(**updates: str) -> WorkspaceRunBinding:
    return _trusted_workspace_run_binding(**_binding_values(**updates))


def _plain_binding(**updates: str) -> WorkspaceRunBinding:
    return WorkspaceRunBinding(**_binding_values(**updates))


def _drift_entries_for_test() -> dict[int, object]:
    read_closure = inspect.getclosurevars(state_scope._DRIFT_READ_SNAPSHOT)
    verified = read_closure.nonlocals["verified_entry_locked"]
    verified_closure = inspect.getclosurevars(verified)
    entries = verified_closure.nonlocals["entries"]
    assert type(entries) is dict
    return entries


def _drift_anchors_for_test() -> dict[int, object]:
    read_closure = inspect.getclosurevars(state_scope._DRIFT_READ_SNAPSHOT)
    verified = read_closure.nonlocals["verified_entry_locked"]
    verified_closure = inspect.getclosurevars(verified)
    anchors = verified_closure.nonlocals["anchors"]
    assert type(anchors) is dict
    return anchors


def _state_error_records_for_test() -> dict[int, object]:
    resolve_closure = inspect.getclosurevars(state_scope._resolve_workspace_state_error)
    records = resolve_closure.nonlocals["records"]
    assert type(records) is dict
    return records


def _state_error_anchors_for_test() -> dict[int, object]:
    resolve_closure = inspect.getclosurevars(state_scope._resolve_workspace_state_error)
    pair_is_valid = resolve_closure.nonlocals["pair_is_valid"]
    pair_closure = inspect.getclosurevars(pair_is_valid)
    anchors = pair_closure.nonlocals["anchors"]
    assert type(anchors) is dict
    return anchors


def _capability_anchors_for_test(validate: object) -> dict[int, object]:
    validate_closure = inspect.getclosurevars(validate)
    anchors = validate_closure.nonlocals["anchors"]
    assert type(anchors) is dict
    return anchors


def _registry_lock_for_test(function: object) -> object:
    closure = inspect.getclosurevars(function)
    lock = closure.nonlocals["lock"]
    assert callable(getattr(lock, "acquire", None))
    assert callable(getattr(lock, "release", None))
    return lock


@pytest.mark.parametrize(
    "registry_function",
    (
        state_scope._resolve_workspace_state_error,
        state_scope._VALIDATE_AUTHORITY_TRUST,
        state_scope._VALIDATE_DESCRIPTOR_TRUST,
        state_scope._VALIDATE_LEGACY_TRUST,
    ),
    ids=("state-error", "authority", "descriptor", "legacy"),
)
def test_state_identity_registry_locks_are_gc_reentrant(
    registry_function: object,
) -> None:
    lock = _registry_lock_for_test(registry_function)
    first_acquired = lock.acquire()
    second_acquired = False
    try:
        assert first_acquired is True
        second_acquired = lock.acquire(blocking=False)
        assert second_acquired is True
    finally:
        if second_acquired:
            lock.release()
        if first_acquired:
            lock.release()


def _exception_chain_for_test(error: BaseException) -> tuple[BaseException, ...]:
    chain: list[BaseException] = []
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__ or current.__context__
    return tuple(chain)


def _golden_run_event() -> dict[str, object]:
    return {
        "event_id": "evt-0001",
        "installation_scope_id": "installation-α",
        "tenant_id": "tenant-01",
        "workspace_id": "workspace-01",
        "run_id": "run-01",
        "seq": 7,
        "request_id": "request-01",
        "user_id": "用户-01",
        "project": "crm",
        "profile_key": "crm",
        "agent_instance_id": "agent-01",
        "event_type": "tool.completed",
        "payload_json": {
            "amount": 12.5,
            "ok": True,
            "tags": ["甲", "乙"],
        },
        "created_at": datetime(
            2026,
            7,
            27,
            12,
            5,
            6,
            123456,
            tzinfo=timezone(timedelta(hours=8)),
        ),
    }


class _MagicProbe:
    def __init__(
        self,
        *,
        equal: bool = True,
        truthy: bool = True,
    ) -> None:
        self.equal = equal
        self.truthy = truthy
        self.calls = {
            "eq": 0,
            "bool": 0,
            "str": 0,
            "repr": 0,
        }

    def __eq__(self, other: object) -> bool:
        del other
        self.calls["eq"] += 1
        return self.equal

    def __bool__(self) -> bool:
        self.calls["bool"] += 1
        return self.truthy

    def __str__(self) -> str:
        self.calls["str"] += 1
        return "enterprise"

    def __repr__(self) -> str:
        self.calls["repr"] += 1
        return "<magic-probe>"

    def assert_unused(self) -> None:
        assert self.calls == {
            "eq": 0,
            "bool": 0,
            "str": 0,
            "repr": 0,
        }


class _TrackedString(str):
    def __new__(cls, value: str) -> _TrackedString:
        instance = super().__new__(cls, value)
        instance.calls = {
            "eq": 0,
            "bool": 0,
            "str": 0,
            "repr": 0,
        }
        return instance

    def __eq__(self, other: object) -> bool:
        del other
        self.calls["eq"] += 1
        return True

    def __bool__(self) -> bool:
        self.calls["bool"] += 1
        return True

    def __str__(self) -> str:
        self.calls["str"] += 1
        return super().__str__()

    def __repr__(self) -> str:
        self.calls["repr"] += 1
        return "<tracked-string>"

    def assert_unused(self) -> None:
        assert self.calls == {
            "eq": 0,
            "bool": 0,
            "str": 0,
            "repr": 0,
        }


class _ObservedMapping(Mapping[str, object]):
    def __init__(self, values: dict[str, object]) -> None:
        self._values = values
        self.calls = {
            "bool": 0,
            "len": 0,
            "iter": 0,
            "getitem": 0,
            "keys": 0,
            "items": 0,
        }

    def __bool__(self) -> bool:
        self.calls["bool"] += 1
        return True

    def __len__(self) -> int:
        self.calls["len"] += 1
        return len(self._values)

    def __iter__(self) -> Iterator[str]:
        self.calls["iter"] += 1
        return iter(self._values)

    def __getitem__(self, key: str) -> object:
        self.calls["getitem"] += 1
        return self._values[key]

    def keys(self):
        self.calls["keys"] += 1
        return self._values.keys()

    def items(self):
        self.calls["items"] += 1
        return self._values.items()

    def assert_unused(self) -> None:
        assert all(count == 0 for count in self.calls.values())


class _ObservedDict(dict[str, object]):
    def __init__(self, values: dict[str, object]) -> None:
        super().__init__(values)
        self.calls = {
            "bool": 0,
            "len": 0,
            "iter": 0,
            "getitem": 0,
            "keys": 0,
            "items": 0,
            "copy": 0,
        }

    def __bool__(self) -> bool:
        self.calls["bool"] += 1
        return super().__len__() > 0

    def __len__(self) -> int:
        self.calls["len"] += 1
        return super().__len__()

    def __iter__(self) -> Iterator[str]:
        self.calls["iter"] += 1
        return super().__iter__()

    def __getitem__(self, key: str) -> object:
        self.calls["getitem"] += 1
        return super().__getitem__(key)

    def keys(self):
        self.calls["keys"] += 1
        return super().keys()

    def items(self):
        self.calls["items"] += 1
        return super().items()

    def copy(self):
        self.calls["copy"] += 1
        return super().copy()

    def assert_unused(self) -> None:
        assert all(count == 0 for count in self.calls.values())


class _ObservedDatetime(datetime):
    calls = 0

    def astimezone(self, tz=None):
        type(self).calls += 1
        return super().astimezone(tz)


class _HostileTimezone(tzinfo):
    def __init__(self, sentinel: str) -> None:
        self.sentinel = sentinel
        self.calls = 0

    def _reject(self) -> None:
        self.calls += 1
        raise RuntimeError(self.sentinel)

    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        del dt
        self._reject()

    def dst(self, dt: datetime | None) -> timedelta | None:
        del dt
        self._reject()

    def tzname(self, dt: datetime | None) -> str | None:
        del dt
        self._reject()


class _RecoveryTicketProbe:
    def __init__(self) -> None:
        self.calls = 0

    def __getattribute__(self, name: str) -> object:
        if name in {"pid", "generation", "_nonce"}:
            calls = object.__getattribute__(self, "calls")
            object.__setattr__(self, "calls", calls + 1)
            raise AssertionError("untrusted recovery ticket attribute was read")
        return object.__getattribute__(self, name)


def test_workspace_state_error_codes_are_stable_and_public_safe() -> None:
    required = {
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
    }

    assert required <= WORKSPACE_STATE_ERROR_CODES
    error = WorkspaceStateError(
        WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
        "Workspace state schema is unavailable",
        retryable=True,
    )
    assert str(error) == "Workspace state schema is unavailable"
    assert error.to_public_dict() == {
        "code": WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
        "message": "Workspace state schema is unavailable",
        "retryable": True,
    }

    with pytest.raises(ValueError):
        WorkspaceStateError("", "message")
    with pytest.raises(ValueError):
        WorkspaceStateError(WORKSPACE_STATE_NOT_FOUND, "")


def test_workspace_state_error_requires_a_registered_exact_triple() -> None:
    specs = state_scope._WORKSPACE_STATE_ERROR_SPECS

    assert set(specs) == WORKSPACE_STATE_ERROR_CODES
    for code, (message, retryable) in specs.items():
        error = WorkspaceStateError(
            code,
            message,
            retryable=retryable,
        )
        assert type(error.code) is str
        assert type(error.message) is str
        assert type(error.retryable) is bool
        assert error.to_public_dict() == {
            "code": code,
            "message": message,
            "retryable": retryable,
        }
        assert repr(error) == f"WorkspaceStateError(code={code!r})"

    with pytest.raises(ValueError):
        WorkspaceStateError(
            WORKSPACE_STATE_NOT_FOUND,
            "raw tenant-01 workspace-01",
        )
    with pytest.raises(ValueError):
        WorkspaceStateError(
            WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
            "Workspace state schema is unavailable",
            retryable=False,
        )


def test_workspace_state_error_invalid_unicode_has_no_raw_exception_chain() -> None:
    sentinel = "raw-state-error-secret-\ud800"

    with pytest.raises(ValueError) as caught:
        WorkspaceStateError(
            WORKSPACE_STATE_NOT_FOUND,
            sentinel,
            retryable=False,
        )

    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert all(
        "raw-state-error-secret" not in str(item)
        for item in _exception_chain_for_test(caught.value)
    )


def test_public_workspace_state_error_factory_only_emits_frozen_errors() -> None:
    for code in WORKSPACE_STATE_ERROR_CODES:
        error = state_scope.workspace_state_error(code)
        expected_message, expected_retryable = state_scope._WORKSPACE_STATE_ERROR_SPECS[
            code
        ]
        assert type(error) is WorkspaceStateError
        assert error.code == code
        assert error.message == expected_message
        assert error.retryable is expected_retryable
        assert error.__cause__ is None
        assert error.__context__ is None

    sentinel = "raw-unknown-state-code-tenant-01"
    for invalid in (sentinel, 1, None, _MagicProbe()):
        with pytest.raises(ValueError) as caught:
            state_scope.workspace_state_error(invalid)  # type: ignore[arg-type]
        assert sentinel not in str(caught.value)
        assert caught.value.__cause__ is None
        assert caught.value.__context__ is None

    class KnownCodeSubclass(str):
        pass

    with pytest.raises(ValueError):
        state_scope.workspace_state_error(
            KnownCodeSubclass(WORKSPACE_STATE_NOT_FOUND)
        )


def test_workspace_state_error_never_coerces_attacker_controlled_values() -> None:
    code_probe = _MagicProbe()
    message_probe = _MagicProbe()
    retryable_probe = _MagicProbe()

    with pytest.raises(ValueError):
        WorkspaceStateError(  # type: ignore[arg-type]
            code_probe,
            message_probe,
            retryable=retryable_probe,
        )

    code_probe.assert_unused()
    message_probe.assert_unused()
    retryable_probe.assert_unused()


def test_workspace_state_error_public_fields_and_args_are_immutable() -> None:
    message, retryable = state_scope._WORKSPACE_STATE_ERROR_SPECS[
        WORKSPACE_STATE_SCHEMA_NOT_EXPANDED
    ]
    error = WorkspaceStateError(
        WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
        message,
        retryable=retryable,
    )

    for name, value in (
        ("code", WORKSPACE_STATE_NOT_FOUND),
        ("message", "raw tenant-01 workspace-01"),
        ("retryable", False),
        ("args", ("raw tenant-01 workspace-01",)),
    ):
        with pytest.raises(AttributeError):
            setattr(error, name, value)


def test_workspace_state_error_projection_ignores_forced_instance_mutation() -> None:
    code = WORKSPACE_STATE_SCHEMA_NOT_EXPANDED
    message, retryable = state_scope._WORKSPACE_STATE_ERROR_SPECS[code]
    error = WorkspaceStateError(code, message, retryable=retryable)

    error.__dict__.update(
        {
            "code": WORKSPACE_STATE_NOT_FOUND,
            "message": "raw tenant-01 workspace-01",
            "retryable": False,
        }
    )
    object.__setattr__(error, "args", ("raw tenant-01 workspace-01",))

    assert error.code == code
    assert error.message == message
    assert error.retryable is retryable
    assert str(error) == message
    assert repr(error) == f"WorkspaceStateError(code={code!r})"
    assert error.to_public_dict() == {
        "code": code,
        "message": message,
        "retryable": retryable,
    }
    assert "tenant-01" not in str(error)
    assert "workspace-01" not in repr(error)


def test_unregistered_workspace_state_error_uses_integrity_fallback() -> None:
    error = WorkspaceStateError.__new__(WorkspaceStateError)
    object.__setattr__(error, "args", ("raw tenant-01 workspace-01",))
    fallback_message, fallback_retryable = state_scope._WORKSPACE_STATE_ERROR_SPECS[
        WORKSPACE_STATE_INTEGRITY_ERROR
    ]

    assert error.to_public_dict() == {
        "code": WORKSPACE_STATE_INTEGRITY_ERROR,
        "message": fallback_message,
        "retryable": fallback_retryable,
    }
    assert str(error) == fallback_message
    assert repr(error) == (
        f"WorkspaceStateError(code={WORKSPACE_STATE_INTEGRITY_ERROR!r})"
    )


def test_workspace_state_error_record_mutation_uses_integrity_fallback() -> None:
    original_code = WORKSPACE_STATE_NOT_FOUND
    original_message, original_retryable = state_scope._WORKSPACE_STATE_ERROR_SPECS[
        original_code
    ]
    error = WorkspaceStateError(
        original_code,
        original_message,
        retryable=original_retryable,
    )
    records = _state_error_records_for_test()
    record = records[id(error)]
    fallback_message, fallback_retryable = state_scope._WORKSPACE_STATE_ERROR_SPECS[
        WORKSPACE_STATE_INTEGRITY_ERROR
    ]

    object.__setattr__(
        record,
        "code",
        WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
    )
    try:
        assert error.code == WORKSPACE_STATE_INTEGRITY_ERROR
        assert error.message == fallback_message
        assert error.retryable is fallback_retryable
        assert str(error) == fallback_message
        assert error.to_public_dict() == {
            "code": WORKSPACE_STATE_INTEGRITY_ERROR,
            "message": fallback_message,
            "retryable": fallback_retryable,
        }
    finally:
        object.__setattr__(record, "code", original_code)


def test_workspace_state_error_subclass_definition_is_rejected() -> None:
    with pytest.raises(TypeError):

        class _ForbiddenWorkspaceStateError(WorkspaceStateError):
            @property
            def code(self) -> str:
                return "RAW_WORKSPACE_STATE_ATTACK_CODE"


def test_workspace_state_error_cannot_be_reinitialized() -> None:
    original_message, original_retryable = state_scope._WORKSPACE_STATE_ERROR_SPECS[
        WORKSPACE_STATE_NOT_FOUND
    ]
    error = WorkspaceStateError(
        WORKSPACE_STATE_NOT_FOUND,
        original_message,
        retryable=original_retryable,
    )
    other_message, other_retryable = state_scope._WORKSPACE_STATE_ERROR_SPECS[
        WORKSPACE_STATE_SCHEMA_NOT_EXPANDED
    ]

    with pytest.raises(ValueError):
        error.__init__(
            WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
            other_message,
            retryable=other_retryable,
        )

    assert error.code == WORKSPACE_STATE_NOT_FOUND
    assert str(error) == original_message
    assert error.args == (original_message,)
    assert error.retryable is original_retryable


def test_workspace_state_error_concurrent_first_init_preserves_winner_args(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = WorkspaceStateError.__new__(WorkspaceStateError)
    first_code = WORKSPACE_STATE_NOT_FOUND
    first_message, first_retryable = state_scope._WORKSPACE_STATE_ERROR_SPECS[
        first_code
    ]
    winner_code = WORKSPACE_STATE_SCHEMA_NOT_EXPANDED
    winner_message, winner_retryable = state_scope._WORKSPACE_STATE_ERROR_SPECS[
        winner_code
    ]
    real_register = state_scope._register_workspace_state_error
    first_waiting = threading.Event()
    winner_registered = threading.Event()

    def ordered_register(
        candidate: WorkspaceStateError,
        *,
        code: str,
    ) -> None:
        if code == first_code:
            first_waiting.set()
            if not winner_registered.wait(timeout=5):
                raise RuntimeError("state error registration race test timed out")
            real_register(candidate, code=code)
            return
        real_register(candidate, code=code)
        winner_registered.set()

    monkeypatch.setattr(
        state_scope,
        "_register_workspace_state_error",
        ordered_register,
    )
    with ThreadPoolExecutor(max_workers=2) as executor:
        losing_init = executor.submit(
            error.__init__,
            first_code,
            first_message,
            retryable=first_retryable,
        )
        assert first_waiting.wait(timeout=5)
        winning_init = executor.submit(
            error.__init__,
            winner_code,
            winner_message,
            retryable=winner_retryable,
        )
        winning_init.result(timeout=5)
        with pytest.raises(ValueError):
            losing_init.result(timeout=5)

    assert error.code == winner_code
    assert str(error) == winner_message
    assert error.args == (winner_message,)
    assert error.retryable is winner_retryable


def test_workspace_state_error_resolution_uses_one_immutable_capture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_message, original_retryable = state_scope._WORKSPACE_STATE_ERROR_SPECS[
        WORKSPACE_STATE_NOT_FOUND
    ]
    error = WorkspaceStateError(
        WORKSPACE_STATE_NOT_FOUND,
        original_message,
        retryable=original_retryable,
    )
    record = _state_error_records_for_test()[id(error)]
    original_code = record.code
    real_compare_digest = state_scope.hmac.compare_digest
    comparisons = 0

    def switch_live_record_after_validation(left: object, right: object) -> bool:
        nonlocal comparisons
        result = real_compare_digest(left, right)
        comparisons += 1
        if comparisons == 2:
            object.__setattr__(
                record,
                "code",
                WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
            )
        return result

    monkeypatch.setattr(
        state_scope.hmac,
        "compare_digest",
        switch_live_record_after_validation,
    )
    try:
        assert error.code == WORKSPACE_STATE_NOT_FOUND
    finally:
        object.__setattr__(record, "code", original_code)


def test_workspace_state_error_anchor_corruption_uses_integrity_fallback() -> None:
    message, retryable = state_scope._WORKSPACE_STATE_ERROR_SPECS[
        WORKSPACE_STATE_NOT_FOUND
    ]
    error = WorkspaceStateError(
        WORKSPACE_STATE_NOT_FOUND,
        message,
        retryable=retryable,
    )
    anchors = _state_error_anchors_for_test()
    anchor = anchors[id(error)]
    assert type(anchor) is tuple
    assert not hasattr(anchor, "__dict__")
    corrupted_seal = bytes([anchor[-1][0] ^ 0xFF]) + anchor[-1][1:]
    anchors[id(error)] = (*anchor[:-1], corrupted_seal)

    assert error.code == WORKSPACE_STATE_INTEGRITY_ERROR
    assert id(error) not in anchors
    assert id(error) not in _state_error_records_for_test()


@pytest.mark.parametrize(
    ("edition", "configured", "expected"),
    [
        ("enterprise", None, False),
        ("enterprise", False, False),
        ("enterprise", True, True),
        ("community", None, True),
        ("community", True, True),
        ("COMMUNITY", None, True),
        (" enterprise ", None, True),
        ("damaged", None, True),
        (None, None, True),
    ],
)
def test_binding_mode_is_build_locked_and_unknown_descriptors_are_strict(
    monkeypatch: pytest.MonkeyPatch,
    edition: object,
    configured: bool | None,
    expected: bool,
) -> None:
    monkeypatch.setattr(state_scope, "PRODUCT_EDITION", edition)
    monkeypatch.setenv("VANGO_PRODUCT_EDITION", "enterprise")
    monkeypatch.setenv("PRODUCT_EDITION", "enterprise")

    assert validate_workspace_state_binding_mode(configured) is expected
    assert workspace_state_mode(configured) == (
        "strict" if expected else "enterprise_legacy"
    )


@pytest.mark.parametrize(
    ("edition", "expected"),
    [
        ("community", "community"),
        ("enterprise", "enterprise"),
        ("COMMUNITY", "unknown"),
        (" enterprise ", "unknown"),
        ("damaged", "unknown"),
        ("社区版", "unknown"),
        ("", "unknown"),
        (None, "unknown"),
    ],
)
def test_workspace_state_build_edition_is_exact_source_descriptor_only(
    monkeypatch: pytest.MonkeyPatch,
    edition: object,
    expected: str,
) -> None:
    monkeypatch.setattr(state_scope, "PRODUCT_EDITION", edition)
    monkeypatch.setenv("VANGO_PRODUCT_EDITION", "enterprise")
    monkeypatch.setenv("PRODUCT_EDITION", "enterprise")

    assert state_scope.workspace_state_build_edition() == expected


def test_workspace_state_build_edition_rejects_proxies_and_string_subclasses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe = _MagicProbe(equal=True, truthy=True)
    monkeypatch.setattr(state_scope, "PRODUCT_EDITION", probe)
    assert state_scope.workspace_state_build_edition() == "unknown"
    probe.assert_unused()

    class CommunityString(str):
        pass

    monkeypatch.setattr(
        state_scope,
        "PRODUCT_EDITION",
        CommunityString("community"),
    )
    assert state_scope.workspace_state_build_edition() == "unknown"


@pytest.mark.parametrize("edition", ["community", "damaged", "", None])
def test_only_exact_enterprise_build_can_explicitly_disable_binding(
    monkeypatch: pytest.MonkeyPatch,
    edition: object,
) -> None:
    monkeypatch.setattr(state_scope, "PRODUCT_EDITION", edition)

    with pytest.raises(WorkspaceStateError) as caught:
        validate_workspace_state_binding_mode(False)

    assert caught.value.code == WORKSPACE_BINDING_REQUIRED


def test_build_descriptor_does_not_call_equality_or_string_proxies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    descriptor = _MagicProbe(equal=True, truthy=True)
    monkeypatch.setattr(state_scope, "PRODUCT_EDITION", descriptor)

    assert validate_workspace_state_binding_mode(None) is True
    assert workspace_state_mode(None) == "strict"
    with pytest.raises(WorkspaceStateError) as caught:
        validate_workspace_state_binding_mode(False)
    assert caught.value.code == WORKSPACE_BINDING_REQUIRED
    descriptor.assert_unused()


def test_build_descriptor_rejects_enterprise_string_subclasses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class EnterpriseString(str):
        pass

    monkeypatch.setattr(
        state_scope,
        "PRODUCT_EDITION",
        EnterpriseString("enterprise"),
    )

    assert validate_workspace_state_binding_mode(None) is True
    with pytest.raises(WorkspaceStateError):
        validate_workspace_state_binding_mode(False)


@pytest.mark.parametrize("configured", [0, 1, "", "false", object()])
def test_binding_mode_rejects_non_boolean_configuration(
    configured: object,
) -> None:
    with pytest.raises(TypeError):
        validate_workspace_state_binding_mode(configured)  # type: ignore[arg-type]


def test_state_write_binding_requires_runtime_trust_and_exact_expectations() -> None:
    with pytest.raises(WorkspaceStateError) as missing:
        require_state_write_binding(None)
    assert missing.value.code == WORKSPACE_BINDING_REQUIRED

    with pytest.raises(WorkspaceStateError) as untrusted:
        require_state_write_binding(_plain_binding())
    assert untrusted.value.code == WORKSPACE_BINDING_UNTRUSTED

    binding = _trusted_binding()
    snapshot = require_state_write_binding(
        binding,
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
        project_id="crm",
        profile_key="crm",
        agent_instance_id="agent-01",
    )
    assert snapshot.binding_proof is binding
    assert tuple(snapshot[1:]) == tuple(_binding_values().values())

    with pytest.raises(WorkspaceStateError) as mismatch:
        require_state_write_binding(binding, workspace_id="workspace-02")
    assert mismatch.value.code == WORKSPACE_BINDING_MISMATCH
    assert "workspace-01" not in str(mismatch.value)
    assert "workspace-02" not in str(mismatch.value)


def test_scope_expectations_never_compare_attacker_controlled_proxies() -> None:
    binding = _trusted_binding()
    descriptor = _trusted_workspace_descriptor_scope(
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
    )
    binding_probe = _MagicProbe(equal=True)
    descriptor_probe = _MagicProbe(equal=True)
    legacy_probe = _MagicProbe(equal=True)
    legacy = _trusted_legacy_workspace_read(
        domain=LegacyStateDomain.SESSION,
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
        project_id="crm",
    )

    with pytest.raises(WorkspaceStateError) as binding_error:
        require_state_write_binding(
            binding,
            workspace_id=binding_probe,  # type: ignore[arg-type]
        )
    with pytest.raises(WorkspaceStateError) as descriptor_error:
        require_workspace_descriptor_scope(
            descriptor,
            workspace_id=descriptor_probe,  # type: ignore[arg-type]
        )
    with pytest.raises(WorkspaceStateError) as legacy_error:
        require_legacy_workspace_read(
            legacy,
            domain=legacy_probe,  # type: ignore[arg-type]
            installation_scope_id="installation-01",
            tenant_id="tenant-01",
            workspace_id="workspace-01",
            project_id="crm",
            row_workspace_id=None,
        )

    assert binding_error.value.code == WORKSPACE_BINDING_MISMATCH
    assert descriptor_error.value.code == WORKSPACE_BINDING_MISMATCH
    assert legacy_error.value.code == WORKSPACE_STATE_LEGACY_AMBIGUOUS
    binding_probe.assert_unused()
    descriptor_probe.assert_unused()
    legacy_probe.assert_unused()


def test_workspace_state_authority_trust_is_identity_and_process_local() -> None:
    binding = _trusted_binding()
    authority = _trusted_workspace_state_authority(
        binding=binding,
        workspace_version=4,
        agent_instance_version=9,
        agent_enabled=True,
    )

    assert authority.runtime_trusted is True
    snapshot = require_workspace_state_authority(authority)
    assert snapshot.authority_proof is authority
    assert snapshot.binding_proof is authority.binding
    assert authority.binding is not binding
    assert authority.binding.model_dump() == binding.model_dump()

    ordinary = WorkspaceStateAuthority(
        binding=binding,
        workspace_version=4,
        agent_instance_version=9,
        agent_enabled=True,
    )
    serialized = {
        "binding": binding.model_dump(),
        "workspace_version": 4,
        "agent_instance_version": 9,
        "agent_enabled": True,
    }
    reconstructed = WorkspaceStateAuthority(
        binding=WorkspaceRunBinding.model_validate(
            json.loads(json.dumps(serialized))["binding"]
        ),
        workspace_version=4,
        agent_instance_version=9,
        agent_enabled=True,
    )
    round_trips = (
        ordinary,
        copy.copy(authority),
        copy.deepcopy(authority),
        pickle.loads(pickle.dumps(authority)),
        reconstructed,
    )
    assert all(item.runtime_trusted is False for item in round_trips)
    assert authority.runtime_trusted is True

    for item in round_trips:
        with pytest.raises(WorkspaceStateError) as caught:
            require_workspace_state_authority(item)
        assert caught.value.code == WORKSPACE_BINDING_UNTRUSTED


def test_disabled_authority_cannot_be_upgraded_by_false_equal_truthy_proxy() -> None:
    authority = _trusted_workspace_state_authority(
        binding=_trusted_binding(),
        workspace_version=1,
        agent_instance_version=1,
        agent_enabled=False,
    )
    probe = _MagicProbe(equal=True, truthy=True)
    object.__setattr__(authority, "agent_enabled", probe)

    assert authority.runtime_trusted is False
    with pytest.raises(WorkspaceStateError) as caught:
        require_workspace_state_authority(authority)
    assert caught.value.code == WORKSPACE_BINDING_UNTRUSTED
    assert repr(authority) == "WorkspaceStateAuthority(<redacted>)"
    probe.assert_unused()


@pytest.mark.parametrize(
    ("field_name", "replacement"),
    [
        ("workspace_version", True),
        ("agent_instance_version", True),
        ("workspace_version", 1.0),
        ("agent_instance_version", 1.0),
    ],
)
def test_authority_runtime_trust_rechecks_exact_version_types(
    field_name: str,
    replacement: object,
) -> None:
    authority = _trusted_workspace_state_authority(
        binding=_trusted_binding(),
        workspace_version=1,
        agent_instance_version=1,
        agent_enabled=True,
    )
    object.__setattr__(authority, field_name, replacement)

    assert authority.runtime_trusted is False
    with pytest.raises(WorkspaceStateError) as caught:
        require_workspace_state_authority(authority)
    assert caught.value.code == WORKSPACE_BINDING_UNTRUSTED


def test_authority_registry_binds_exact_binding_identity() -> None:
    original_binding = _trusted_binding()
    replacement_binding = _trusted_binding()
    authority = _trusted_workspace_state_authority(
        binding=original_binding,
        workspace_version=2,
        agent_instance_version=3,
        agent_enabled=True,
    )
    record = state_scope._TRUSTED_STATE_AUTHORITIES[id(authority)]
    owned_binding = authority.binding

    assert record.binding_reference is not None
    assert owned_binding is not original_binding
    assert owned_binding.model_dump() == original_binding.model_dump()
    assert record.binding_reference() is owned_binding
    object.__setattr__(authority, "binding", replacement_binding)

    assert replacement_binding.model_dump() == original_binding.model_dump()
    assert authority.runtime_trusted is False
    with pytest.raises(WorkspaceStateError) as caught:
        require_workspace_state_authority(authority)
    assert caught.value.code == WORKSPACE_BINDING_UNTRUSTED


def test_descriptor_and_legacy_trust_do_not_call_equal_value_proxies() -> None:
    descriptor = _trusted_workspace_descriptor_scope(
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
    )
    legacy = _trusted_legacy_workspace_read(
        domain=LegacyStateDomain.SESSION,
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
        project_id="crm",
    )
    descriptor_probe = _MagicProbe(equal=True)
    legacy_probe = _MagicProbe(equal=True)
    object.__setattr__(descriptor, "workspace_id", descriptor_probe)
    object.__setattr__(legacy, "workspace_id", legacy_probe)

    assert descriptor.runtime_trusted is False
    assert legacy.runtime_trusted is False
    with pytest.raises(WorkspaceStateError) as descriptor_error:
        require_workspace_descriptor_scope(
            descriptor,
            workspace_id="workspace-01",
        )
    with pytest.raises(WorkspaceStateError) as legacy_error:
        require_legacy_workspace_read(
            legacy,
            domain=LegacyStateDomain.SESSION,
            installation_scope_id="installation-01",
            tenant_id="tenant-01",
            workspace_id="workspace-01",
            project_id="crm",
            row_workspace_id=None,
        )
    assert descriptor_error.value.code == WORKSPACE_BINDING_UNTRUSTED
    assert legacy_error.value.code == WORKSPACE_STATE_LEGACY_READ_DISABLED
    descriptor_probe.assert_unused()
    legacy_probe.assert_unused()


@pytest.mark.parametrize(
    "field_name",
    ["installation_scope_id", "tenant_id", "workspace_id"],
)
@pytest.mark.parametrize("replacement_kind", ["proxy", "str-subclass"])
def test_descriptor_trust_rechecks_every_field_without_magic_calls(
    field_name: str,
    replacement_kind: str,
) -> None:
    descriptor = _trusted_workspace_descriptor_scope(
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
    )
    replacement: _MagicProbe | _TrackedString
    if replacement_kind == "proxy":
        replacement = _MagicProbe(equal=True)
    else:
        replacement = _TrackedString(getattr(descriptor, field_name))
    object.__setattr__(descriptor, field_name, replacement)

    assert descriptor.runtime_trusted is False
    with pytest.raises(WorkspaceStateError) as caught:
        require_workspace_descriptor_scope(descriptor)
    assert caught.value.code == WORKSPACE_BINDING_UNTRUSTED
    replacement.assert_unused()


@pytest.mark.parametrize(
    "field_name",
    [
        "domain",
        "installation_scope_id",
        "tenant_id",
        "workspace_id",
        "project_id",
    ],
)
@pytest.mark.parametrize("replacement_kind", ["proxy", "str-subclass"])
def test_legacy_trust_rechecks_every_field_without_magic_calls(
    field_name: str,
    replacement_kind: str,
) -> None:
    legacy = _trusted_legacy_workspace_read(
        domain=LegacyStateDomain.SESSION,
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
        project_id="crm",
    )
    replacement: _MagicProbe | _TrackedString
    if replacement_kind == "proxy":
        replacement = _MagicProbe(equal=True)
    else:
        raw_value = (
            legacy.domain.value
            if field_name == "domain"
            else getattr(legacy, field_name)
        )
        replacement = _TrackedString(raw_value)
    object.__setattr__(legacy, field_name, replacement)

    assert legacy.runtime_trusted is False
    with pytest.raises(WorkspaceStateError) as caught:
        require_legacy_workspace_read(
            legacy,
            domain=LegacyStateDomain.SESSION,
            installation_scope_id="installation-01",
            tenant_id="tenant-01",
            workspace_id="workspace-01",
            project_id="crm",
            row_workspace_id=None,
        )
    assert caught.value.code == WORKSPACE_STATE_LEGACY_READ_DISABLED
    replacement.assert_unused()


@pytest.mark.parametrize(
    "field_name",
    ["workspace_version", "agent_instance_version"],
)
def test_authority_version_proxies_never_run_equality_or_coercion(
    field_name: str,
) -> None:
    authority = _trusted_workspace_state_authority(
        binding=_trusted_binding(),
        workspace_version=1,
        agent_instance_version=1,
        agent_enabled=True,
    )
    stored_probe = _MagicProbe(equal=True, truthy=True)
    object.__setattr__(authority, field_name, stored_probe)

    assert authority.runtime_trusted is False
    stored_probe.assert_unused()

    fresh_authority = _trusted_workspace_state_authority(
        binding=_trusted_binding(),
        workspace_version=1,
        agent_instance_version=1,
        agent_enabled=True,
    )
    expected_probe = _MagicProbe(equal=True, truthy=True)
    with pytest.raises(TypeError):
        require_workspace_state_authority(
            fresh_authority,
            **{field_name: expected_probe},  # type: ignore[arg-type]
        )
    expected_probe.assert_unused()


def test_capability_registry_uses_exact_type_tags_and_digest_only() -> None:
    authority = _trusted_workspace_state_authority(
        binding=_trusted_binding(),
        workspace_version=1,
        agent_instance_version=1,
        agent_enabled=True,
    )
    descriptor = _trusted_workspace_descriptor_scope(
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
    )
    authority_record = state_scope._TRUSTED_STATE_AUTHORITIES[id(authority)]
    descriptor_registry = state_scope._TRUSTED_DESCRIPTOR_SCOPES
    descriptor_record = descriptor_registry[id(descriptor)]

    for record in (authority_record, descriptor_record):
        assert type(record.type_tag) is bytes
        assert type(record.fingerprint) is bytes
        assert len(record.fingerprint) == 32
        rendered = repr(record)
        assert rendered == "_TrustRecord(<redacted>)"
        assert "installation-01" not in rendered
        assert "tenant-01" not in rendered
        assert "workspace-01" not in rendered
        assert "agent-01" not in rendered

    descriptor_registry[id(descriptor)] = authority_record
    try:
        assert descriptor.runtime_trusted is False
    finally:
        descriptor_registry[id(descriptor)] = descriptor_record
    assert descriptor.runtime_trusted is False


def test_capability_anchor_corruption_revokes_authority() -> None:
    authority = _trusted_workspace_state_authority(
        binding=_trusted_binding(),
        workspace_version=1,
        agent_instance_version=1,
        agent_enabled=True,
    )
    anchors = _capability_anchors_for_test(state_scope._VALIDATE_AUTHORITY_TRUST)
    anchor = anchors[id(authority)]
    assert type(anchor) is tuple
    assert not hasattr(anchor, "__dict__")
    with pytest.raises((AttributeError, TypeError)):
        object.__setattr__(anchor, "fingerprint", b"0" * 32)
    corrupted_seal = bytes([anchor[-1][0] ^ 0xFF]) + anchor[-1][1:]
    anchors[id(authority)] = (*anchor[:-1], corrupted_seal)

    assert authority.runtime_trusted is False
    with pytest.raises(WorkspaceStateError) as caught:
        require_workspace_state_authority(authority)
    assert caught.value.code == WORKSPACE_BINDING_UNTRUSTED


@pytest.mark.parametrize("attack", ["mutate_record", "replace_record"])
def test_authority_record_cannot_be_resigned_after_force_mutation(
    attack: str,
) -> None:
    authority = _trusted_workspace_state_authority(
        binding=_trusted_binding(),
        workspace_version=1,
        agent_instance_version=1,
        agent_enabled=False,
    )
    registry = state_scope._TRUSTED_STATE_AUTHORITIES
    original_record = registry[id(authority)]
    object.__setattr__(authority, "agent_enabled", True)
    changed_capture = state_scope._capture_authority(authority)
    assert changed_capture is not None

    if attack == "mutate_record":
        object.__setattr__(
            original_record,
            "fingerprint",
            changed_capture.fingerprint,
        )
    else:
        registry[id(authority)] = replace(
            original_record,
            fingerprint=changed_capture.fingerprint,
        )
    try:
        assert authority.runtime_trusted is False
        with pytest.raises(WorkspaceStateError) as caught:
            require_workspace_state_authority(authority)
        assert caught.value.code == WORKSPACE_BINDING_UNTRUSTED
    finally:
        object.__setattr__(authority, "agent_enabled", False)
        object.__setattr__(
            original_record,
            "fingerprint",
            state_scope._capture_authority(authority).fingerprint,
        )
        registry[id(authority)] = original_record


def test_authority_record_validation_uses_one_immutable_capture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    authority = _trusted_workspace_state_authority(
        binding=_trusted_binding(),
        workspace_version=1,
        agent_instance_version=1,
        agent_enabled=False,
    )
    record = state_scope._TRUSTED_STATE_AUTHORITIES[id(authority)]
    original_fingerprint = record.fingerprint
    object.__setattr__(authority, "agent_enabled", True)
    changed_capture = state_scope._capture_authority(authority)
    assert changed_capture is not None
    changed_fingerprint = changed_capture.fingerprint
    original_compare = state_scope.hmac.compare_digest
    authority_tag_calls = 0

    def scheduled_compare(left: object, right: object) -> bool:
        nonlocal authority_tag_calls
        result = original_compare(left, right)
        if (
            type(left) is bytes
            and type(right) is bytes
            and left == state_scope._AUTHORITY_TYPE_TAG
            and right == state_scope._AUTHORITY_TYPE_TAG
        ):
            authority_tag_calls += 1
            if authority_tag_calls == 3:
                object.__setattr__(
                    record,
                    "fingerprint",
                    changed_fingerprint,
                )
        elif (
            type(left) is bytes
            and type(right) is bytes
            and left == changed_fingerprint
            and right == changed_fingerprint
        ):
            object.__setattr__(
                record,
                "fingerprint",
                original_fingerprint,
            )
        return result

    monkeypatch.setattr(
        state_scope.hmac,
        "compare_digest",
        scheduled_compare,
    )
    try:
        assert authority.runtime_trusted is False
    finally:
        monkeypatch.undo()
        object.__setattr__(
            record,
            "fingerprint",
            original_fingerprint,
        )
        object.__setattr__(authority, "agent_enabled", False)


def test_authority_binding_identity_validation_uses_one_immutable_capture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    authority = _trusted_workspace_state_authority(
        binding=_trusted_binding(),
        workspace_version=1,
        agent_instance_version=1,
        agent_enabled=True,
    )
    original_binding = authority.binding
    replacement_binding = _trusted_workspace_run_binding(
        **{
            field_name: getattr(original_binding, field_name)
            for field_name in _binding_values()
        }
    )
    record = state_scope._TRUSTED_STATE_AUTHORITIES[id(authority)]
    original_binding_reference = record.binding_reference
    replacement_binding_reference = weakref.ref(replacement_binding)
    object.__setattr__(authority, "binding", replacement_binding)
    capture = state_scope._capture_authority(authority)
    assert capture is not None
    object.__setattr__(
        record,
        "binding_reference",
        replacement_binding_reference,
    )
    real_getpid = state_scope.os.getpid

    def restore_live_record_after_identity_match() -> int:
        object.__setattr__(
            record,
            "binding_reference",
            original_binding_reference,
        )
        return real_getpid()

    monkeypatch.setattr(
        state_scope.os,
        "getpid",
        restore_live_record_after_identity_match,
    )
    try:
        assert (
            state_scope._VALIDATE_AUTHORITY_TRUST(
                authority,
                fingerprint=capture.fingerprint,
                binding_proof=replacement_binding,
            )
            is False
        )
    finally:
        object.__setattr__(authority, "binding", original_binding)
        object.__setattr__(
            record,
            "binding_reference",
            original_binding_reference,
        )


@pytest.mark.parametrize(
    ("kind", "field_name", "replacement_value"),
    [
        ("descriptor", "workspace_id", "workspace-02"),
        ("legacy", "project_id", "erp"),
    ],
)
def test_non_authority_capability_record_cannot_be_resigned(
    kind: str,
    field_name: str,
    replacement_value: str,
) -> None:
    if kind == "descriptor":
        capability = _trusted_workspace_descriptor_scope(
            installation_scope_id="installation-01",
            tenant_id="tenant-01",
            workspace_id="workspace-01",
        )
        registry = state_scope._TRUSTED_DESCRIPTOR_SCOPES
        capture = state_scope._capture_descriptor
    else:
        capability = _trusted_legacy_workspace_read(
            domain=LegacyStateDomain.SESSION,
            installation_scope_id="installation-01",
            tenant_id="tenant-01",
            workspace_id="workspace-01",
            project_id="crm",
        )
        registry = state_scope._TRUSTED_LEGACY_READS
        capture = state_scope._capture_legacy
    original_record = registry[id(capability)]
    original_value = getattr(capability, field_name)
    object.__setattr__(capability, field_name, replacement_value)
    changed_capture = capture(capability)
    assert changed_capture is not None
    object.__setattr__(
        original_record,
        "fingerprint",
        changed_capture.fingerprint,
    )
    try:
        assert capability.runtime_trusted is False
    finally:
        object.__setattr__(capability, field_name, original_value)
        restored_capture = capture(capability)
        assert restored_capture is not None
        object.__setattr__(
            original_record,
            "fingerprint",
            restored_capture.fingerprint,
        )


def test_authority_factory_requires_trusted_binding_and_valid_versions() -> None:
    with pytest.raises(WorkspaceStateError) as caught:
        _trusted_workspace_state_authority(
            binding=_plain_binding(),
            workspace_version=1,
            agent_instance_version=1,
            agent_enabled=True,
        )
    assert caught.value.code == WORKSPACE_BINDING_UNTRUSTED

    for bad_version in (0, -1, True):
        with pytest.raises((TypeError, ValueError)):
            WorkspaceStateAuthority(
                binding=_plain_binding(),
                workspace_version=bad_version,  # type: ignore[arg-type]
                agent_instance_version=1,
                agent_enabled=True,
            )

    with pytest.raises(TypeError):
        WorkspaceStateAuthority(
            binding=_plain_binding(),
            workspace_version=1,
            agent_instance_version=True,  # type: ignore[arg-type]
            agent_enabled=True,
        )
    with pytest.raises(TypeError):
        WorkspaceStateAuthority(
            binding=_plain_binding(),
            workspace_version=1,
            agent_instance_version=1,
            agent_enabled=1,  # type: ignore[arg-type]
        )


def test_authority_rejects_disabled_agent_and_public_objects_are_frozen() -> None:
    disabled = _trusted_workspace_state_authority(
        binding=_trusted_binding(),
        workspace_version=1,
        agent_instance_version=1,
        agent_enabled=False,
    )
    descriptor = _trusted_workspace_descriptor_scope(
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
    )
    legacy = _trusted_legacy_workspace_read(
        domain=LegacyStateDomain.SESSION,
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
        project_id="crm",
    )

    with pytest.raises(WorkspaceStateError) as caught:
        require_workspace_state_authority(disabled)
    assert caught.value.code == state_scope.WORKSPACE_STATE_AGENT_DISABLED
    disabled_snapshot = require_workspace_state_authority(
        disabled,
        require_enabled=False,
    )
    assert disabled_snapshot.authority_proof is disabled
    assert disabled_snapshot.agent_enabled is False

    for capability in (disabled, descriptor, legacy):
        assert not hasattr(capability, "__dict__")
    assert repr(disabled) == "WorkspaceStateAuthority(<redacted>)"
    assert repr(descriptor) == "WorkspaceDescriptorScope(<redacted>)"
    assert repr(legacy) == "LegacyWorkspaceRead(<redacted>)"
    for capability in (disabled, descriptor, legacy):
        rendered = repr(capability)
        assert "installation-01" not in rendered
        assert "tenant-01" not in rendered
        assert "workspace-01" not in rendered
        assert "agent-01" not in rendered
    with pytest.raises(FrozenInstanceError):
        disabled.agent_enabled = True  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        descriptor.workspace_id = "workspace-02"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        legacy.project_id = "erp"  # type: ignore[misc]


@pytest.mark.parametrize(
    ("field_name", "value", "error_type"),
    [
        ("workspace_version", True, TypeError),
        ("workspace_version", 0, ValueError),
        ("agent_instance_version", True, TypeError),
        ("agent_instance_version", 0, ValueError),
    ],
)
def test_authority_expected_versions_are_strict_positive_integers(
    field_name: str,
    value: object,
    error_type: type[Exception],
) -> None:
    authority = _trusted_workspace_state_authority(
        binding=_trusted_binding(),
        workspace_version=1,
        agent_instance_version=1,
        agent_enabled=True,
    )

    with pytest.raises(error_type):
        require_workspace_state_authority(
            authority,
            **{field_name: value},  # type: ignore[arg-type]
        )


def test_authority_versions_are_bounded_to_signed_64_bit() -> None:
    with pytest.raises(ValueError):
        _trusted_workspace_state_authority(
            binding=_trusted_binding(),
            workspace_version=2**63,
            agent_instance_version=1,
            agent_enabled=True,
        )


def test_force_mutated_huge_authority_version_fails_closed() -> None:
    authority = _trusted_workspace_state_authority(
        binding=_trusted_binding(),
        workspace_version=1,
        agent_instance_version=1,
        agent_enabled=True,
    )
    object.__setattr__(authority, "workspace_version", 10**5000)
    try:
        assert authority.runtime_trusted is False
        with pytest.raises(WorkspaceStateError) as caught:
            require_workspace_state_authority(authority)
        assert caught.value.code == WORKSPACE_BINDING_UNTRUSTED
        assert caught.value.__cause__ is None
        assert caught.value.__context__ is None
    finally:
        object.__setattr__(authority, "workspace_version", 1)


def test_trust_registries_are_pid_bound_and_release_weak_references(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    authority = _trusted_workspace_state_authority(
        binding=_trusted_binding(),
        workspace_version=1,
        agent_instance_version=1,
        agent_enabled=True,
    )
    descriptor = _trusted_workspace_descriptor_scope(
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
    )
    legacy = _trusted_legacy_workspace_read(
        domain=LegacyStateDomain.SESSION,
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
        project_id="crm",
    )
    registered = (
        (
            authority,
            state_scope._TRUSTED_STATE_AUTHORITIES,
            _capability_anchors_for_test(state_scope._VALIDATE_AUTHORITY_TRUST),
        ),
        (
            descriptor,
            state_scope._TRUSTED_DESCRIPTOR_SCOPES,
            _capability_anchors_for_test(state_scope._VALIDATE_DESCRIPTOR_TRUST),
        ),
        (
            legacy,
            state_scope._TRUSTED_LEGACY_READS,
            _capability_anchors_for_test(state_scope._VALIDATE_LEGACY_TRUST),
        ),
    )
    real_pid = os.getpid()
    for capability, registry, anchors in registered:
        record = registry[id(capability)]
        assert record.pid == real_pid
        assert record.reference() is capability
        assert id(capability) in anchors

    monkeypatch.setattr(state_scope.os, "getpid", lambda: real_pid + 1)
    assert authority.runtime_trusted is False
    assert descriptor.runtime_trusted is False
    assert legacy.runtime_trusted is False
    monkeypatch.undo()

    refs_and_registries = tuple(
        (weakref.ref(capability), id(capability), registry, anchors)
        for capability, registry, anchors in registered
    )
    del (
        registered,
        authority,
        descriptor,
        legacy,
        capability,
        registry,
        anchors,
        record,
    )
    gc.collect()
    for reference, object_id, registry, anchors in refs_and_registries:
        assert reference() is None
        assert object_id not in registry
        assert object_id not in anchors


def test_descriptor_scope_only_authorizes_payload_free_descriptor_lookup() -> None:
    scope = _trusted_workspace_descriptor_scope(
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
    )

    assert scope.runtime_trusted is True
    assert scope.content_read_allowed is False
    assert scope.mutation_allowed is False
    snapshot = require_workspace_descriptor_scope(
        scope,
        tenant_id="tenant-01",
        workspace_id="workspace-01",
    )
    assert snapshot.descriptor_proof is scope
    assert tuple(snapshot[1:]) == (
        "installation-01",
        "tenant-01",
        "workspace-01",
    )

    ordinary = WorkspaceDescriptorScope(**asdict(scope))
    json_copy = WorkspaceDescriptorScope(
        **json.loads(json.dumps(asdict(scope), ensure_ascii=False))
    )
    round_trips = (
        ordinary,
        copy.copy(scope),
        copy.deepcopy(scope),
        pickle.loads(pickle.dumps(scope)),
        json_copy,
    )
    assert all(item.runtime_trusted is False for item in round_trips)
    assert scope.runtime_trusted is True

    with pytest.raises(WorkspaceStateError) as mismatch:
        require_workspace_descriptor_scope(scope, workspace_id="workspace-02")
    assert mismatch.value.code == WORKSPACE_BINDING_MISMATCH
    assert "workspace-01" not in repr(mismatch.value)
    assert "workspace-02" not in repr(mismatch.value)

    with pytest.raises(TypeError):
        WorkspaceDescriptorScope(
            installation_scope_id=True,  # type: ignore[arg-type]
            tenant_id="tenant-01",
            workspace_id="workspace-01",
        )


def test_legacy_read_token_is_null_row_read_only_and_not_serializable_trust() -> None:
    token = _trusted_legacy_workspace_read(
        domain=LegacyStateDomain.SESSION,
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
        project_id="crm",
    )

    assert token.runtime_trusted is True
    assert token.null_workspace_rows_only is True
    assert token.mutation_allowed is False
    snapshot = require_legacy_workspace_read(
        token,
        domain=LegacyStateDomain.SESSION,
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
        project_id="crm",
        row_workspace_id=None,
    )
    assert snapshot.legacy_proof is token
    assert snapshot.domain is LegacyStateDomain.SESSION

    ordinary = LegacyWorkspaceRead(**asdict(token))
    json_copy = LegacyWorkspaceRead(
        **json.loads(json.dumps(asdict(token), ensure_ascii=False))
    )
    round_trips = (
        ordinary,
        copy.copy(token),
        copy.deepcopy(token),
        pickle.loads(pickle.dumps(token)),
        json_copy,
    )
    assert all(item.runtime_trusted is False for item in round_trips)
    assert token.runtime_trusted is True

    with pytest.raises(WorkspaceStateError) as non_legacy:
        require_legacy_workspace_read(
            token,
            domain=LegacyStateDomain.SESSION,
            installation_scope_id="installation-01",
            tenant_id="tenant-01",
            workspace_id="workspace-01",
            project_id="crm",
            row_workspace_id="workspace-01",
        )
    assert non_legacy.value.code == WORKSPACE_STATE_LEGACY_READ_DISABLED

    with pytest.raises(WorkspaceStateError) as mismatched_resolver:
        require_legacy_workspace_read(
            token,
            domain=LegacyStateDomain.SESSION,
            installation_scope_id="installation-02",
            tenant_id="tenant-01",
            workspace_id="workspace-02",
            project_id="crm",
            row_workspace_id=None,
        )
    assert mismatched_resolver.value.code == WORKSPACE_STATE_LEGACY_AMBIGUOUS


@pytest.mark.parametrize("project_id", ["biao", "unknown", "", "CRM"])
def test_legacy_read_factory_rejects_non_community_projects(
    project_id: str,
) -> None:
    with pytest.raises(WorkspaceStateError) as caught:
        _trusted_legacy_workspace_read(
            domain=LegacyStateDomain.MEMORY,
            installation_scope_id="installation-01",
            tenant_id="tenant-01",
            workspace_id="workspace-01",
            project_id=project_id,
        )
    assert caught.value.code == WORKSPACE_STATE_LEGACY_AMBIGUOUS


def test_binding_digest_and_namespace_are_stable_and_id_free() -> None:
    binding = _trusted_binding()

    assert (
        binding_digest(binding)
        == "e263cf0dede867eb7f3618970be0a924e0737e584b5f85a9f0f26ee43dc6c9ef"
    )
    namespace = binding_namespace_v2(binding, "conversation-01")
    assert namespace == (
        "workspace-state-v2:"
        "e263cf0dede867eb7f3618970be0a924e0737e584b5f85a9f0f26ee43dc6c9ef:"
        "1fa1fd8b54c5db5901dd38b8342758f1703bda4666b462bf9f1a53b35b59e95d"
    )
    assert all(raw not in namespace for raw in _binding_values().values())
    assert namespace != binding_namespace_v2(binding, "conversation-02")
    assert namespace != binding_namespace_v2(
        _trusted_binding(workspace_id="workspace-02"),
        "conversation-01",
    )

    with pytest.raises(WorkspaceStateError) as caught:
        binding_digest(_plain_binding())
    assert caught.value.code == WORKSPACE_BINDING_UNTRUSTED
    with pytest.raises(ValueError):
        binding_namespace_v2(binding, "")


def test_run_event_v2_canonical_serializer_has_cross_backend_golden_hash() -> None:
    event = _golden_run_event()
    original = copy.deepcopy(event)
    expected_body = (
        '{"agent_instance_id":"agent-01",'
        '"created_at":"2026-07-27T04:05:06.123456Z",'
        '"event_id":"evt-0001",'
        '"event_type":"tool.completed",'
        '"hash_version":"workspace-run-event-v2",'
        '"installation_scope_id":"installation-α",'
        '"payload_json":"{\\"amount\\":12.5,\\"ok\\":true,'
        '\\"tags\\":[\\"甲\\",\\"乙\\"]}",'
        '"profile_key":"crm",'
        '"project":"crm",'
        '"request_id":"request-01",'
        '"run_id":"run-01",'
        '"seq":7,'
        '"tenant_id":"tenant-01",'
        '"thread_id":null,'
        '"trace_id":null,'
        '"user_id":"用户-01",'
        '"workspace_id":"workspace-01"}'
    )

    assert canonical_run_event_v2(event) == expected_body
    assert (
        hash_run_event_v2(event)
        == "095e7c193934ebc91c4d4f5e1c7c1b4b56c2c2964bb057ccf076df2df01f21f1"
    )
    assert event == original

    decoded = json.loads(expected_body)
    assert decoded["hash_version"] == RUN_EVENT_HASH_VERSION_V2
    assert decoded["trace_id"] is None
    assert decoded["thread_id"] is None


def test_run_event_v2_normalizes_offsets_payload_and_optional_nulls() -> None:
    event = _golden_run_event()
    event["created_at"] = "2026-07-27T12:05:06.123456+08:00"
    event["payload_json"] = '{ "z": 1, "nested": {"b": 2, "a": 1} }'
    body = json.loads(canonical_run_event_v2(event))

    assert body["created_at"] == "2026-07-27T04:05:06.123456Z"
    assert body["payload_json"] == '{"nested":{"a":1,"b":2},"z":1}'
    assert body["trace_id"] is None
    assert body["thread_id"] is None
    assert body["hash_version"] == RUN_EVENT_HASH_VERSION_V2


@pytest.mark.parametrize(
    "update",
    [
        {"hash_version": "unknown"},
        {"unknown": "field"},
        {"seq": True},
        {"seq": 0},
        {"created_at": "2026-07-27T04:05:06"},
        {"payload_json": {"not-json": object()}},
        {"payload_json": {"nan": float("nan")}},
        {"payload_json": '{"duplicate":1,"duplicate":2}'},
    ],
)
def test_run_event_v2_rejects_ambiguous_or_noncanonical_input(
    update: dict[str, object],
) -> None:
    event = _golden_run_event()
    event.update(update)

    with pytest.raises(WorkspaceStateError) as caught:
        canonical_run_event_v2(event)

    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR


@pytest.mark.parametrize(
    "payload_json",
    [
        {"bad": "\ud800"},
        {"bad": "\udfff"},
        {"\ud800": "bad-key"},
        '{"bad":"\\ud800"}',
        '{"bad":"\\udfff"}',
    ],
)
def test_run_event_canonical_body_rejects_lone_surrogates(
    payload_json: object,
) -> None:
    event = _golden_run_event()
    event["payload_json"] = payload_json

    with pytest.raises(WorkspaceStateError) as caught:
        canonical_run_event_v2(event)

    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR


def test_run_event_canonical_body_preserves_valid_emoji_and_utf8_hash() -> None:
    event = _golden_run_event()
    event["payload_json"] = {
        "emoji": "😀",
        "escaped_pair": "\ud83d\ude00",
    }

    body = canonical_run_event_v2(event)
    encoded = body.encode("utf-8", errors="strict")

    assert "😀" in body
    assert "\ud83d" not in body
    assert "\ude00" not in body
    assert hash_run_event_v2(event) == hashlib.sha256(encoded).hexdigest()


@pytest.mark.parametrize(
    "operation_name",
    [
        "normalize_run_event_v2_fields",
        "canonical_run_event_v2",
        "hash_run_event_v2",
    ],
)
@pytest.mark.parametrize("container_type", [_ObservedMapping, _ObservedDict])
def test_run_event_rejects_custom_top_level_mapping_without_magic_calls(
    operation_name: str,
    container_type: type[_ObservedMapping] | type[_ObservedDict],
) -> None:
    source = container_type(_golden_run_event())
    operation = getattr(state_scope, operation_name)

    with pytest.raises(WorkspaceStateError) as caught:
        operation(source)

    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR
    source.assert_unused()


@pytest.mark.parametrize(
    "operation_name",
    [
        "normalize_run_event_v2_fields",
        "canonical_run_event_v2",
        "hash_run_event_v2",
    ],
)
def test_run_event_rejects_mapping_proxy_top_level(
    operation_name: str,
) -> None:
    source = MappingProxyType(_golden_run_event())
    operation = getattr(state_scope, operation_name)

    with pytest.raises(WorkspaceStateError) as caught:
        operation(source)

    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR


@pytest.mark.parametrize("payload_type", [_ObservedMapping, _ObservedDict])
def test_run_event_rejects_custom_payload_mapping_without_magic_calls(
    payload_type: type[_ObservedMapping] | type[_ObservedDict],
) -> None:
    event = _golden_run_event()
    payload = payload_type({"ok": True})
    event["payload_json"] = payload

    with pytest.raises(WorkspaceStateError) as caught:
        canonical_run_event_v2(event)

    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR
    payload.assert_unused()


def test_run_event_rejects_datetime_subclass_without_calling_override() -> None:
    event = _golden_run_event()
    _ObservedDatetime.calls = 0
    event["created_at"] = _ObservedDatetime(
        2026,
        7,
        27,
        4,
        5,
        6,
        123456,
        tzinfo=timezone.utc,
    )

    with pytest.raises(WorkspaceStateError) as caught:
        canonical_run_event_v2(event)

    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR
    assert _ObservedDatetime.calls == 0


def test_run_event_rejects_hostile_timezone_without_calling_it() -> None:
    sentinel = "hostile-timezone-secret-never-expose"
    hostile_timezone = _HostileTimezone(sentinel)
    event = _golden_run_event()
    event["created_at"] = datetime(
        2026,
        7,
        27,
        4,
        5,
        6,
        123456,
        tzinfo=hostile_timezone,
    )

    with pytest.raises(WorkspaceStateError) as caught:
        canonical_run_event_v2(event)

    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR
    assert hostile_timezone.calls == 0
    assert all(
        sentinel not in str(item) for item in _exception_chain_for_test(caught.value)
    )


def test_run_event_invalid_datetime_has_no_raw_exception_chain() -> None:
    sentinel = "invalid-datetime-secret-never-expose"
    event = _golden_run_event()
    event["created_at"] = sentinel

    with pytest.raises(WorkspaceStateError) as caught:
        canonical_run_event_v2(event)

    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert all(
        sentinel not in str(item) for item in _exception_chain_for_test(caught.value)
    )


@pytest.mark.parametrize("payload_kind", ["dict", "json_text"])
def test_run_event_rejects_payload_deeper_than_budget(
    payload_kind: str,
) -> None:
    nested: object = 0
    for _ in range(65):
        nested = {"value": nested}
    event = _golden_run_event()
    if payload_kind == "dict":
        event["payload_json"] = nested
    else:
        event["payload_json"] = json.dumps(nested, separators=(",", ":"))

    with pytest.raises(WorkspaceStateError) as caught:
        canonical_run_event_v2(event)

    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_run_event_deep_payload_never_escapes_recursion_error() -> None:
    nested: object = 0
    for _ in range(1500):
        nested = [nested]
    event = _golden_run_event()
    event["payload_json"] = {"value": nested}

    with pytest.raises(WorkspaceStateError) as caught:
        canonical_run_event_v2(event)

    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_run_event_rejects_payload_over_node_budget() -> None:
    event = _golden_run_event()
    event["payload_json"] = {"items": [0] * 10_000}

    with pytest.raises(WorkspaceStateError) as caught:
        canonical_run_event_v2(event)

    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR


def test_run_event_rejects_payload_over_utf8_byte_budget() -> None:
    event = _golden_run_event()
    event["payload_json"] = {"value": "x" * 1_048_577}

    with pytest.raises(WorkspaceStateError) as caught:
        canonical_run_event_v2(event)

    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR


def test_run_event_dict_payload_checks_byte_budget_before_normalization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event = _golden_run_event()
    oversized = "x" * 1_048_577
    event["payload_json"] = {"value": oversized}
    original_normalize = state_scope._normalize_unicode_scalar_text
    oversized_calls = 0

    def guarded_normalize(value: object) -> str:
        nonlocal oversized_calls
        if value is oversized:
            oversized_calls += 1
            raise AssertionError("oversized value reached Unicode normalization")
        return original_normalize(value)

    monkeypatch.setattr(
        state_scope,
        "_normalize_unicode_scalar_text",
        guarded_normalize,
    )

    with pytest.raises(WorkspaceStateError) as caught:
        canonical_run_event_v2(event)

    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR
    assert oversized_calls == 0


def test_run_event_seq_is_bounded_to_signed_64_bit() -> None:
    maximum = _golden_run_event()
    maximum["seq"] = 2**63 - 1
    assert state_scope.normalize_run_event_v2_fields(maximum)["seq"] == 2**63 - 1

    overflow = _golden_run_event()
    overflow["seq"] = 2**63
    with pytest.raises(WorkspaceStateError) as caught:
        canonical_run_event_v2(overflow)
    assert caught.value.code == WORKSPACE_STATE_INTEGRITY_ERROR


def test_drift_latch_is_sticky_low_cardinality_and_blocks_future_writes() -> None:
    latch = WorkspaceStateDriftLatch()

    assert latch.latched is False
    assert latch.snapshot().generation == 0
    assert latch.snapshot().writes_accepted is False
    latch.raise_if_latched()
    first = latch.latch(
        reason=WorkspaceStateDriftReason.SECONDARY_WRITE_FAILED,
        subject_digest="a" * 64,
    )
    second = latch.latch(
        reason=WorkspaceStateDriftReason.PAYLOAD_MISMATCH,
        subject_digest="b" * 64,
    )

    assert latch.latched is True
    assert first.generation == 1
    assert second.generation == 2
    assert second.reason is WorkspaceStateDriftReason.SECONDARY_WRITE_FAILED
    assert second.subject_digest == "a" * 64
    assert second.writes_accepted is False
    with pytest.raises(WorkspaceStateError) as caught:
        latch.raise_if_latched()
    assert caught.value.code == WORKSPACE_STATE_BACKEND_DRIFT
    assert "a" * 64 not in str(caught.value)
    assert "a" * 64 not in repr(caught.value)

    failed_ticket = latch.begin_recovery()
    assert (
        latch.recover_if_healthy(
            failed_ticket,
            schema_capability_ok=True,
            audit_head_ok=False,
            scoped_probe_ok=True,
        )
        is False
    )
    assert latch.latched is True
    with pytest.raises(WorkspaceStateError) as consumed:
        latch.recover_if_healthy(
            failed_ticket,
            schema_capability_ok=True,
            audit_head_ok=True,
            scoped_probe_ok=True,
        )
    assert consumed.value.code == state_scope.WORKSPACE_STATE_RECOVERY_STALE
    successful_ticket = latch.begin_recovery()
    assert (
        latch.recover_if_healthy(
            successful_ticket,
            schema_capability_ok=True,
            audit_head_ok=True,
            scoped_probe_ok=True,
        )
        is True
    )
    assert latch.latched is False
    assert latch.snapshot().generation == 3
    latch.raise_if_latched()


def test_drift_latch_rejects_raw_or_unbounded_observation_values() -> None:
    latch = WorkspaceStateDriftLatch()

    with pytest.raises(ValueError):
        latch.latch(
            reason=WorkspaceStateDriftReason.HEAD_MISMATCH,
            subject_digest="workspace-raw-id",
        )
    with pytest.raises(ValueError):
        latch.latch(  # type: ignore[arg-type]
            reason="backend exploded: postgresql://secret",
            subject_digest="a" * 64,
        )


def test_drift_latch_pid_change_preserves_red_until_verified_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    latch = WorkspaceStateDriftLatch()
    latch.latch(
        reason=WorkspaceStateDriftReason.CAPABILITY_MISMATCH,
        subject_digest="c" * 64,
    )
    original_generation = latch.snapshot().generation
    real_pid = os.getpid()

    monkeypatch.setattr(state_scope.os, "getpid", lambda: real_pid + 1)
    assert latch.latched is True
    assert latch.snapshot().generation == original_generation + 1
    assert latch.snapshot().reason is WorkspaceStateDriftReason.PROCESS_CHANGED
    with pytest.raises(WorkspaceStateError) as caught:
        latch.require_write_allowed()
    assert caught.value.code == WORKSPACE_STATE_BACKEND_DRIFT
    failed_ticket = latch.begin_recovery()
    assert (
        latch.recover_if_healthy(
            failed_ticket,
            schema_capability_ok=True,
            audit_head_ok=True,
            scoped_probe_ok=False,
        )
        is False
    )
    assert latch.latched is True
    successful_ticket = latch.begin_recovery()
    assert (
        latch.recover_if_healthy(
            successful_ticket,
            schema_capability_ok=True,
            audit_head_ok=True,
            scoped_probe_ok=True,
        )
        is True
    )
    assert latch.latched is False


def test_green_latch_pid_change_fails_closed_until_new_process_proof(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    latch = WorkspaceStateDriftLatch()
    real_pid = os.getpid()

    monkeypatch.setattr(state_scope.os, "getpid", lambda: real_pid + 1)
    snapshot = latch.snapshot()

    assert snapshot.latched is True
    assert snapshot.reason is WorkspaceStateDriftReason.PROCESS_CHANGED
    assert snapshot.generation == 1
    assert snapshot.writes_accepted is False
    ticket = latch.begin_recovery()
    assert (
        latch.recover_if_healthy(
            ticket,
            schema_capability_ok=True,
            audit_head_ok=True,
            scoped_probe_ok=True,
        )
        is True
    )
    assert latch.latched is False


def test_stale_recovery_ticket_cannot_clear_a_new_drift_generation() -> None:
    latch = WorkspaceStateDriftLatch()
    latch.latch(
        reason=WorkspaceStateDriftReason.HEAD_MISMATCH,
        subject_digest="d" * 64,
    )
    ticket = latch.begin_recovery()
    workers_ready = threading.Barrier(2)
    drift_recorded = threading.Event()

    def record_new_drift() -> None:
        workers_ready.wait(timeout=5)
        latch.latch(
            reason=WorkspaceStateDriftReason.PAYLOAD_MISMATCH,
            subject_digest="e" * 64,
        )
        drift_recorded.set()

    def attempt_stale_recovery() -> str:
        workers_ready.wait(timeout=5)
        assert drift_recorded.wait(timeout=5)
        try:
            latch.recover_if_healthy(
                ticket,
                schema_capability_ok=True,
                audit_head_ok=True,
                scoped_probe_ok=True,
            )
        except WorkspaceStateError as exc:
            return exc.code
        return "unexpected-success"

    with ThreadPoolExecutor(max_workers=2) as executor:
        drift_future = executor.submit(record_new_drift)
        recovery_future = executor.submit(attempt_stale_recovery)
        drift_future.result(timeout=5)
        recovery_code = recovery_future.result(timeout=5)

    assert recovery_code == state_scope.WORKSPACE_STATE_RECOVERY_STALE
    assert latch.latched is True
    assert latch.snapshot().generation == 2


def test_recovery_ticket_is_identity_bound_one_time_and_not_pickleable() -> None:
    latch = WorkspaceStateDriftLatch()
    latch.latch(
        reason=WorkspaceStateDriftReason.CAPABILITY_MISMATCH,
        subject_digest="f" * 64,
    )
    ticket = latch.begin_recovery()
    copied = copy.copy(ticket)
    deep_copied = copy.deepcopy(ticket)
    forged = state_scope.WorkspaceStateRecoveryTicket(
        pid=ticket.pid,
        generation=ticket.generation,
        _nonce=ticket._nonce,
    )

    assert repr(ticket) == "WorkspaceStateRecoveryTicket(<redacted>)"
    for invalid_ticket in (copied, deep_copied, forged):
        with pytest.raises(WorkspaceStateError) as caught:
            latch.recover_if_healthy(
                invalid_ticket,
                schema_capability_ok=True,
                audit_head_ok=True,
                scoped_probe_ok=True,
            )
        assert caught.value.code == state_scope.WORKSPACE_STATE_RECOVERY_STALE

    with pytest.raises(TypeError):
        pickle.dumps(ticket)
    assert (
        latch.recover_if_healthy(
            ticket,
            schema_capability_ok=True,
            audit_head_ok=True,
            scoped_probe_ok=True,
        )
        is True
    )
    with pytest.raises(WorkspaceStateError) as replay:
        latch.recover_if_healthy(
            ticket,
            schema_capability_ok=True,
            audit_head_ok=True,
            scoped_probe_ok=True,
        )
    assert replay.value.code == state_scope.WORKSPACE_STATE_RECOVERY_STALE


def test_recovery_ticket_cannot_cross_latch_identity() -> None:
    first = WorkspaceStateDriftLatch()
    second = WorkspaceStateDriftLatch()
    first.latch(
        reason=WorkspaceStateDriftReason.HEAD_MISMATCH,
        subject_digest="1" * 64,
    )
    second.latch(
        reason=WorkspaceStateDriftReason.HEAD_MISMATCH,
        subject_digest="2" * 64,
    )
    ticket = first.begin_recovery()

    with pytest.raises(WorkspaceStateError) as caught:
        second.recover_if_healthy(
            ticket,
            schema_capability_ok=True,
            audit_head_ok=True,
            scoped_probe_ok=True,
        )
    assert caught.value.code == state_scope.WORKSPACE_STATE_RECOVERY_STALE
    assert first.latched is True
    assert second.latched is True


def test_non_exact_recovery_ticket_is_rejected_without_attribute_access() -> None:
    latch = WorkspaceStateDriftLatch()
    latch.latch(
        reason=WorkspaceStateDriftReason.HEAD_MISMATCH,
        subject_digest="9" * 64,
    )
    valid_ticket = latch.begin_recovery()
    probe = _RecoveryTicketProbe()

    with pytest.raises(WorkspaceStateError) as caught:
        latch.recover_if_healthy(
            probe,  # type: ignore[arg-type]
            schema_capability_ok=True,
            audit_head_ok=True,
            scoped_probe_ok=True,
        )
    assert caught.value.code == state_scope.WORKSPACE_STATE_RECOVERY_STALE
    assert probe.calls == 0
    assert (
        latch.recover_if_healthy(
            valid_ticket,
            schema_capability_ok=True,
            audit_head_ok=True,
            scoped_probe_ok=True,
        )
        is True
    )


def test_new_recovery_ticket_invalidates_old_without_inverse_consumption() -> None:
    latch = WorkspaceStateDriftLatch()
    latch.latch(
        reason=WorkspaceStateDriftReason.HEAD_MISMATCH,
        subject_digest="7" * 64,
    )
    old_ticket = latch.begin_recovery()
    current_ticket = latch.begin_recovery()

    with pytest.raises(WorkspaceStateError) as stale:
        latch.recover_if_healthy(
            old_ticket,
            schema_capability_ok=True,
            audit_head_ok=True,
            scoped_probe_ok=True,
        )
    assert stale.value.code == state_scope.WORKSPACE_STATE_RECOVERY_STALE
    assert (
        latch.recover_if_healthy(
            current_ticket,
            schema_capability_ok=True,
            audit_head_ok=True,
            scoped_probe_ok=True,
        )
        is True
    )


def test_pid_change_stales_old_ticket_without_consuming_new_ticket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    latch = WorkspaceStateDriftLatch()
    latch.latch(
        reason=WorkspaceStateDriftReason.DESCRIPTOR_MISMATCH,
        subject_digest="8" * 64,
    )
    old_ticket = latch.begin_recovery()
    real_pid = os.getpid()
    monkeypatch.setattr(state_scope.os, "getpid", lambda: real_pid + 1)
    assert latch.snapshot().reason is WorkspaceStateDriftReason.PROCESS_CHANGED
    current_ticket = latch.begin_recovery()

    with pytest.raises(WorkspaceStateError) as stale:
        latch.recover_if_healthy(
            old_ticket,
            schema_capability_ok=True,
            audit_head_ok=True,
            scoped_probe_ok=True,
        )
    assert stale.value.code == state_scope.WORKSPACE_STATE_RECOVERY_STALE
    assert (
        latch.recover_if_healthy(
            current_ticket,
            schema_capability_ok=True,
            audit_head_ok=True,
            scoped_probe_ok=True,
        )
        is True
    )


def test_writes_accepted_prevents_same_process_online_recovery() -> None:
    latch = WorkspaceStateDriftLatch()

    latch.require_write_allowed()
    assert latch.snapshot().writes_accepted is True
    latch.latch(
        reason=WorkspaceStateDriftReason.SECONDARY_WRITE_FAILED,
        subject_digest="3" * 64,
    )

    with pytest.raises(WorkspaceStateError) as caught:
        latch.begin_recovery()
    assert caught.value.code == state_scope.WORKSPACE_STATE_RECOVERY_STALE
    assert latch.latched is True


def test_global_latch_registers_at_fork_when_platform_supports_it() -> None:
    assert type(state_scope._AT_FORK_REGISTERED) is bool
    if hasattr(os, "register_at_fork"):
        assert state_scope._AT_FORK_REGISTERED is True


def test_drift_snapshot_is_a_detached_value_object() -> None:
    latch = WorkspaceStateDriftLatch()
    public = latch.snapshot()

    object.__setattr__(public, "latched", True)
    object.__setattr__(
        public,
        "reason",
        WorkspaceStateDriftReason.PAYLOAD_MISMATCH,
    )
    object.__setattr__(public, "generation", 999)
    object.__setattr__(public, "writes_accepted", True)

    internal = latch.snapshot()
    assert latch.latched is False
    assert internal.latched is False
    assert internal.reason is None
    assert internal.generation == 0
    assert internal.writes_accepted is False
    assert internal is not public
    assert latch.snapshot() is not internal


@pytest.mark.parametrize("method_name", ["latch", "mark_drift"])
def test_drift_transition_result_cannot_be_mutated_green(
    method_name: str,
) -> None:
    latch = WorkspaceStateDriftLatch()
    transition = getattr(latch, method_name)
    public = transition(
        reason=WorkspaceStateDriftReason.SECONDARY_WRITE_FAILED,
        subject_digest="4" * 64,
    )

    object.__setattr__(public, "latched", False)
    object.__setattr__(public, "reason", None)
    object.__setattr__(public, "subject_digest", None)
    object.__setattr__(public, "generation", 0)

    with pytest.raises(WorkspaceStateError) as caught:
        latch.require_write_allowed()
    assert caught.value.code == WORKSPACE_STATE_BACKEND_DRIFT
    internal = latch.snapshot()
    assert internal.latched is True
    assert internal.reason is WorkspaceStateDriftReason.SECONDARY_WRITE_FAILED
    assert internal.subject_digest == "4" * 64
    assert internal.generation == 1


def test_public_writes_accepted_mutation_cannot_enable_online_recovery() -> None:
    latch = WorkspaceStateDriftLatch()
    latch.require_write_allowed()
    public = latch.latch(
        reason=WorkspaceStateDriftReason.POST_WRITE_MISMATCH,
        subject_digest="5" * 64,
    )
    assert public.writes_accepted is True

    object.__setattr__(public, "writes_accepted", False)
    with pytest.raises(WorkspaceStateError) as caught:
        latch.begin_recovery()
    assert caught.value.code == state_scope.WORKSPACE_STATE_RECOVERY_STALE
    assert latch.snapshot().writes_accepted is True


def test_drift_latch_instance_exposes_no_replaceable_authority_fields() -> None:
    latch = WorkspaceStateDriftLatch()

    assert not hasattr(latch, "__dict__")
    for field_name in (
        "_snapshot",
        "_state",
        "_pid",
        "_lock",
        "_active_ticket_reference",
        "_active_nonce_digest",
    ):
        assert not hasattr(latch, field_name)
        with pytest.raises(AttributeError):
            object.__setattr__(latch, field_name, object())


def test_reinitializing_drift_latch_cannot_clear_red_state() -> None:
    latch = WorkspaceStateDriftLatch()
    latch.latch(
        reason=WorkspaceStateDriftReason.HEAD_MISMATCH,
        subject_digest="6" * 64,
    )

    latch.__init__()

    with pytest.raises(WorkspaceStateError) as caught:
        latch.require_write_allowed()
    assert caught.value.code == WORKSPACE_STATE_BACKEND_DRIFT
    assert latch.snapshot().latched is True


@pytest.mark.parametrize("copier", [copy.copy, copy.deepcopy])
def test_copying_drift_latch_cannot_clone_authority(copier: object) -> None:
    latch = WorkspaceStateDriftLatch()

    with pytest.raises(TypeError):
        copier(latch)  # type: ignore[operator]


def test_drift_latch_cannot_be_pickled_or_used_without_registration() -> None:
    latch = WorkspaceStateDriftLatch()
    with pytest.raises(TypeError):
        pickle.dumps(latch)

    unregistered = object.__new__(WorkspaceStateDriftLatch)
    with pytest.raises(WorkspaceStateError) as caught:
        unregistered.require_write_allowed()
    assert caught.value.code == WORKSPACE_STATE_BACKEND_DRIFT


@pytest.mark.parametrize("replay", ["entry", "current_cell"])
@pytest.mark.parametrize(
    "operation_name",
    ["snapshot", "require_write_allowed", "begin_recovery"],
)
def test_old_valid_drift_state_replay_fails_closed(
    replay: str,
    operation_name: str,
) -> None:
    latch = WorkspaceStateDriftLatch()
    entries = _drift_entries_for_test()
    green_entry = entries[id(latch)]
    latch.latch(
        reason=WorkspaceStateDriftReason.HEAD_MISMATCH,
        subject_digest="9" * 64,
    )
    red_entry = entries[id(latch)]
    red_cell = red_entry.current

    if replay == "entry":
        entries[id(latch)] = green_entry
    else:
        object.__setattr__(red_entry, "current", green_entry.current)
    try:
        operation = getattr(latch, operation_name)
        with pytest.raises(WorkspaceStateError) as caught:
            operation()
        assert caught.value.code == WORKSPACE_STATE_BACKEND_DRIFT
    finally:
        object.__setattr__(red_entry, "current", red_cell)
        entries[id(latch)] = red_entry

    assert latch.snapshot().latched is True


def test_drift_validation_returns_one_detached_red_capture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    latch = WorkspaceStateDriftLatch()
    latch.require_write_allowed()
    entries = _drift_entries_for_test()
    green_cell = entries[id(latch)].current
    latch.latch(
        reason=WorkspaceStateDriftReason.HEAD_MISMATCH,
        subject_digest="4" * 64,
    )
    red_entry = entries[id(latch)]
    red_cell = red_entry.current
    real_getpid = state_scope.os.getpid
    validation_finished = threading.Event()
    allow_consumer = threading.Event()

    def getpid_after_validation() -> int:
        validation_finished.set()
        if not allow_consumer.wait(timeout=5):
            raise RuntimeError("drift capture race test timed out")
        return real_getpid()

    monkeypatch.setattr(state_scope.os, "getpid", getpid_after_validation)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(latch.require_write_allowed)
        assert validation_finished.wait(timeout=5)
        object.__setattr__(red_entry, "current", green_cell)
        allow_consumer.set()
        try:
            with pytest.raises(WorkspaceStateError) as caught:
                future.result(timeout=5)
            assert caught.value.code == WORKSPACE_STATE_BACKEND_DRIFT
        finally:
            allow_consumer.set()
            object.__setattr__(red_entry, "current", red_cell)

    assert latch.snapshot().latched is True


def test_old_drift_entry_cannot_restore_consumed_ticket_authority() -> None:
    latch = WorkspaceStateDriftLatch()
    latch.latch(
        reason=WorkspaceStateDriftReason.POST_WRITE_MISMATCH,
        subject_digest="8" * 64,
    )
    entries = _drift_entries_for_test()
    old_ticket = latch.begin_recovery()
    old_ticket_entry = entries[id(latch)]
    current_ticket = latch.begin_recovery()
    assert (
        latch.recover_if_healthy(
            current_ticket,
            schema_capability_ok=True,
            audit_head_ok=True,
            scoped_probe_ok=True,
        )
        is True
    )
    current_entry = entries[id(latch)]

    entries[id(latch)] = old_ticket_entry
    try:
        with pytest.raises(WorkspaceStateError) as caught:
            latch.recover_if_healthy(
                old_ticket,
                schema_capability_ok=True,
                audit_head_ok=True,
                scoped_probe_ok=True,
            )
        assert caught.value.code == WORKSPACE_STATE_BACKEND_DRIFT
    finally:
        entries[id(latch)] = current_entry

    assert latch.snapshot().latched is False


@pytest.mark.parametrize("corruption", ["seal", "cross_latch"])
def test_drift_anchor_corruption_fails_closed(corruption: str) -> None:
    latch = WorkspaceStateDriftLatch()
    latch.latch(
        reason=WorkspaceStateDriftReason.DESCRIPTOR_MISMATCH,
        subject_digest="7" * 64,
    )
    anchors = _drift_anchors_for_test()
    original_anchor = anchors[id(latch)]
    assert type(original_anchor) is tuple
    assert not hasattr(original_anchor, "__dict__")
    with pytest.raises((AttributeError, TypeError)):
        object.__setattr__(original_anchor, "generation", 0)

    if corruption == "seal":
        corrupted_seal = (
            bytes([original_anchor[-1][0] ^ 0xFF]) + original_anchor[-1][1:]
        )
        replacement_anchor = (*original_anchor[:-1], corrupted_seal)
    else:
        other = WorkspaceStateDriftLatch()
        replacement_anchor = anchors[id(other)]
    anchors[id(latch)] = replacement_anchor
    try:
        for operation in (
            latch.snapshot,
            latch.require_write_allowed,
            latch.begin_recovery,
        ):
            with pytest.raises(WorkspaceStateError) as caught:
                operation()
            assert caught.value.code == WORKSPACE_STATE_BACKEND_DRIFT
    finally:
        anchors[id(latch)] = original_anchor

    assert latch.snapshot().latched is True


@pytest.mark.parametrize("corruption", ["seal", "state_nonce", "cross_latch"])
def test_live_drift_cell_corruption_fails_closed(
    corruption: str,
) -> None:
    latch = WorkspaceStateDriftLatch()
    latch.latch(
        reason=WorkspaceStateDriftReason.CAPABILITY_MISMATCH,
        subject_digest="0" * 64,
    )
    valid_ticket = latch.begin_recovery()
    other = WorkspaceStateDriftLatch()
    entries = _drift_entries_for_test()
    original_entry = entries[id(latch)]
    original_cell = original_entry.current

    if corruption == "seal":
        replacement_cell = replace(
            original_cell,
            seal=bytes([original_cell.seal[0] ^ 0xFF]) + original_cell.seal[1:],
        )
    elif corruption == "state_nonce":
        replacement_cell = replace(
            original_cell,
            state_nonce=bytes([original_cell.state_nonce[0] ^ 0xFF])
            + original_cell.state_nonce[1:],
        )
    else:
        replacement_cell = entries[id(other)].current
    entries[id(latch)] = replace(
        original_entry,
        current=replacement_cell,
    )
    try:
        for operation in (
            latch.snapshot,
            latch.begin_recovery,
            lambda: latch.recover_if_healthy(
                valid_ticket,
                schema_capability_ok=True,
                audit_head_ok=True,
                scoped_probe_ok=True,
            ),
        ):
            with pytest.raises(WorkspaceStateError) as caught:
                operation()
            assert caught.value.code == WORKSPACE_STATE_BACKEND_DRIFT
    finally:
        entries[id(latch)] = original_entry

    assert (
        latch.recover_if_healthy(
            valid_ticket,
            schema_capability_ok=True,
            audit_head_ok=True,
            scoped_probe_ok=True,
        )
        is True
    )


def test_drift_store_weakref_cleanup_removes_dead_identity() -> None:
    entries = _drift_entries_for_test()
    anchors = _drift_anchors_for_test()
    latch = WorkspaceStateDriftLatch()
    object_id = id(latch)
    reference = weakref.ref(latch)
    assert object_id in entries
    assert object_id in anchors

    del latch
    gc.collect()

    assert reference() is None
    assert object_id not in entries
    assert object_id not in anchors
    fresh = WorkspaceStateDriftLatch()
    fresh.require_write_allowed()
    assert fresh.snapshot().latched is False


def test_after_fork_ignores_non_weakref_latch_reference_without_calling_it() -> None:
    class _HostileReference:
        def __init__(self) -> None:
            self.calls = 0

        def __call__(self) -> object:
            self.calls += 1
            raise RuntimeError("hostile reference must not be called")

    latch = WorkspaceStateDriftLatch()
    entries = _drift_entries_for_test()
    entry = entries[id(latch)]
    original_reference = entry.latch_reference
    hostile_reference = _HostileReference()
    object.__setattr__(entry, "latch_reference", hostile_reference)
    try:
        state_scope._DRIFT_AFTER_FORK_IN_CHILD()
    finally:
        object.__setattr__(entry, "latch_reference", original_reference)

    assert hostile_reference.calls == 0
    assert latch.snapshot().latched is False


@pytest.mark.skipif(not hasattr(os, "fork"), reason="POSIX fork is unavailable")
def test_real_fork_reanchors_all_live_latches_without_changing_parent() -> None:
    first = WorkspaceStateDriftLatch()
    second = WorkspaceStateDriftLatch()
    first.require_write_allowed()
    second.latch(
        reason=WorkspaceStateDriftReason.HEAD_MISMATCH,
        subject_digest="a" * 64,
    )
    first_parent = first.snapshot()
    second_parent = second.snapshot()
    read_fd, write_fd = os.pipe()
    fork = getattr(os, "fork")
    child_pid = fork()
    if child_pid == 0:
        os.close(read_fd)
        passed = False
        try:
            entries = _drift_entries_for_test()
            current_pid = os.getpid()
            child_cells = (
                entries[id(first)].current,
                entries[id(second)].current,
            )
            passed = all(
                cell.pid == current_pid
                and cell.latched is True
                and cell.reason is WorkspaceStateDriftReason.PROCESS_CHANGED
                and cell.writes_accepted is False
                for cell in child_cells
            )
        finally:
            os.write(write_fd, b"1" if passed else b"0")
            os.close(write_fd)
            os._exit(0)

    os.close(write_fd)
    readable, _, _ = select.select([read_fd], [], [], 10)
    if not readable:
        os.kill(child_pid, getattr(signal, "SIGKILL", signal.SIGTERM))
        os.waitpid(child_pid, 0)
        pytest.fail("forked drift-latch verification timed out")
    child_result = os.read(read_fd, 1)
    os.close(read_fd)
    _, child_status = os.waitpid(child_pid, 0)

    assert child_result == b"1"
    assert child_status == 0
    assert first.snapshot() == first_parent
    assert second.snapshot() == second_parent


def test_state_write_binding_returns_immutable_value_snapshot() -> None:
    binding = _trusted_binding()
    scope = require_state_write_binding(binding)

    assert type(scope).__name__ == "WorkspaceRunScopeSnapshot"
    assert scope.binding_proof is binding
    assert {
        field_name: getattr(scope, field_name) for field_name in _binding_values()
    } == _binding_values()
    assert repr(scope) == "WorkspaceRunScopeSnapshot(<redacted>)"
    assert str(scope) == "WorkspaceRunScopeSnapshot(<redacted>)"

    with pytest.raises((AttributeError, TypeError)):
        scope.workspace_id = "workspace-other"
    with pytest.raises((AttributeError, TypeError)):
        object.__setattr__(scope, "workspace_id", "workspace-other")


def test_binding_digest_consumes_only_the_validated_capture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    binding = _trusted_binding()
    expected = binding_digest(binding)
    original_require = state_scope.require_state_write_binding

    def mutate_after_require(*args: object, **kwargs: object):
        result = original_require(*args, **kwargs)
        binding.__dict__["tenant_id"] = "tenant-other"
        return result

    monkeypatch.setattr(
        state_scope,
        "require_state_write_binding",
        mutate_after_require,
    )

    assert binding_digest(binding) == expected


def test_require_authority_returns_detached_value_snapshot() -> None:
    authority = _trusted_workspace_state_authority(
        binding=_trusted_binding(),
        workspace_version=4,
        agent_instance_version=9,
        agent_enabled=True,
    )
    snapshot = require_workspace_state_authority(authority)

    assert type(snapshot).__name__ == "WorkspaceStateAuthoritySnapshot"
    assert snapshot.authority_proof is authority
    assert snapshot.binding_proof is authority.binding
    assert snapshot.workspace_version == 4
    assert snapshot.agent_instance_version == 9
    assert snapshot.agent_enabled is True
    assert snapshot.project_id == "crm"
    assert repr(snapshot) == "WorkspaceStateAuthoritySnapshot(<redacted>)"
    assert str(snapshot) == "WorkspaceStateAuthoritySnapshot(<redacted>)"

    object.__setattr__(authority, "workspace_version", 999)
    object.__setattr__(authority, "agent_enabled", False)
    assert snapshot.workspace_version == 4
    assert snapshot.agent_enabled is True
    with pytest.raises((AttributeError, TypeError)):
        object.__setattr__(snapshot, "agent_enabled", False)


def test_require_descriptor_returns_detached_value_snapshot() -> None:
    descriptor = _trusted_workspace_descriptor_scope(
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
    )
    snapshot = require_workspace_descriptor_scope(descriptor)

    assert type(snapshot).__name__ == "WorkspaceDescriptorScopeSnapshot"
    assert snapshot.descriptor_proof is descriptor
    assert snapshot.workspace_id == "workspace-01"
    assert snapshot.content_read_allowed is False
    assert snapshot.mutation_allowed is False
    assert repr(snapshot) == "WorkspaceDescriptorScopeSnapshot(<redacted>)"

    object.__setattr__(descriptor, "workspace_id", "workspace-other")
    assert snapshot.workspace_id == "workspace-01"
    with pytest.raises((AttributeError, TypeError)):
        object.__setattr__(snapshot, "workspace_id", "workspace-other")


def test_require_legacy_returns_detached_value_snapshot() -> None:
    legacy = _trusted_legacy_workspace_read(
        domain=LegacyStateDomain.SESSION,
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
        project_id="crm",
    )
    snapshot = require_legacy_workspace_read(
        legacy,
        domain=LegacyStateDomain.SESSION,
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
        project_id="crm",
        row_workspace_id=None,
    )

    assert type(snapshot).__name__ == "LegacyWorkspaceReadSnapshot"
    assert snapshot.legacy_proof is legacy
    assert snapshot.domain is LegacyStateDomain.SESSION
    assert snapshot.workspace_id == "workspace-01"
    assert snapshot.null_workspace_rows_only is True
    assert snapshot.mutation_allowed is False
    assert repr(snapshot) == "LegacyWorkspaceReadSnapshot(<redacted>)"

    object.__setattr__(legacy, "workspace_id", "workspace-other")
    assert snapshot.workspace_id == "workspace-01"
    with pytest.raises((AttributeError, TypeError)):
        object.__setattr__(snapshot, "workspace_id", "workspace-other")


def test_disabled_authority_match_then_enable_is_never_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    authority = _trusted_workspace_state_authority(
        binding=_trusted_binding(),
        workspace_version=4,
        agent_instance_version=9,
        agent_enabled=False,
    )
    original_match = state_scope._is_trusted
    mutated = False

    def mutate_after_match(*args: object, **kwargs: object) -> bool:
        nonlocal mutated
        matched = original_match(*args, **kwargs)
        if matched and not mutated:
            mutated = True
            object.__setattr__(authority, "agent_enabled", True)
        return matched

    monkeypatch.setattr(state_scope, "_is_trusted", mutate_after_match)

    with pytest.raises(WorkspaceStateError) as caught:
        require_workspace_state_authority(authority)
    assert caught.value.code in {
        state_scope.WORKSPACE_BINDING_UNTRUSTED,
        state_scope.WORKSPACE_STATE_AGENT_DISABLED,
    }


def test_authority_match_then_source_toggle_returns_only_matched_capture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    authority = _trusted_workspace_state_authority(
        binding=_trusted_binding(),
        workspace_version=4,
        agent_instance_version=9,
        agent_enabled=True,
    )
    alternate_binding = _trusted_binding(
        tenant_id="tenant-02",
        workspace_id="workspace-02",
    )
    original_match = state_scope._is_trusted
    mutated = False

    def mutate_after_match(*args: object, **kwargs: object) -> bool:
        nonlocal mutated
        matched = original_match(*args, **kwargs)
        if matched and not mutated:
            mutated = True
            object.__setattr__(authority, "binding", alternate_binding)
            object.__setattr__(authority, "workspace_version", 999)
        return matched

    monkeypatch.setattr(state_scope, "_is_trusted", mutate_after_match)
    snapshot = require_workspace_state_authority(authority)

    assert snapshot.tenant_id == "tenant-01"
    assert snapshot.workspace_id == "workspace-01"
    assert snapshot.workspace_version == 4
    assert snapshot.binding_proof is not alternate_binding


def test_descriptor_match_then_source_toggle_returns_only_matched_capture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    descriptor = _trusted_workspace_descriptor_scope(
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
    )
    original_match = state_scope._is_trusted
    mutated = False

    def mutate_after_match(*args: object, **kwargs: object) -> bool:
        nonlocal mutated
        matched = original_match(*args, **kwargs)
        if matched and not mutated:
            mutated = True
            object.__setattr__(descriptor, "workspace_id", "workspace-other")
        return matched

    monkeypatch.setattr(state_scope, "_is_trusted", mutate_after_match)
    snapshot = require_workspace_descriptor_scope(descriptor)

    assert snapshot.workspace_id == "workspace-01"
    assert snapshot.descriptor_proof is descriptor


def test_legacy_match_then_scope_toggle_cannot_authorize_new_bucket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    legacy = _trusted_legacy_workspace_read(
        domain=LegacyStateDomain.SESSION,
        installation_scope_id="installation-01",
        tenant_id="tenant-01",
        workspace_id="workspace-01",
        project_id="crm",
    )
    original_match = state_scope._is_trusted
    mutated = False

    def mutate_after_match(*args: object, **kwargs: object) -> bool:
        nonlocal mutated
        matched = original_match(*args, **kwargs)
        if matched and not mutated:
            mutated = True
            object.__setattr__(legacy, "project_id", "erp")
        return matched

    monkeypatch.setattr(state_scope, "_is_trusted", mutate_after_match)

    with pytest.raises(WorkspaceStateError) as caught:
        require_legacy_workspace_read(
            legacy,
            domain=LegacyStateDomain.SESSION,
            installation_scope_id="installation-01",
            tenant_id="tenant-01",
            workspace_id="workspace-01",
            project_id="erp",
            row_workspace_id=None,
        )
    assert caught.value.code == WORKSPACE_STATE_LEGACY_AMBIGUOUS
