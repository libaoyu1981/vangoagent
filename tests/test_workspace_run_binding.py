from __future__ import annotations

import copy
import gc
import os
import pickle
import threading
import weakref
from collections.abc import Mapping
from typing import Any

import pytest
from pydantic import ValidationError

import vango_harness.context as context_module
from vango_harness.context import (
    Identity,
    RunContext,
    TenantContext,
    WorkspaceBindingError,
    WorkspaceRunBinding,
    _trusted_workspace_run_binding,
    record_workspace_binding_rejection,
    workspace_binding_metrics_snapshot,
)


class _MagicMethodProbe:
    def __init__(self, equal_to: object) -> None:
        self.equal_to = equal_to
        self.calls = {
            "eq": 0,
            "bool": 0,
            "str": 0,
            "repr": 0,
        }

    def __eq__(self, other: object) -> bool:
        self.calls["eq"] += 1
        return type(other) is type(self.equal_to) and other == self.equal_to

    def __bool__(self) -> bool:
        self.calls["bool"] += 1
        return True

    def __str__(self) -> str:
        self.calls["str"] += 1
        return "magic-method-probe"

    def __repr__(self) -> str:
        self.calls["repr"] += 1
        return "_MagicMethodProbe(<redacted>)"

    def __hash__(self) -> int:
        return hash(self.equal_to)


class _HostileDict(dict):
    def __init__(self) -> None:
        super().__init__()
        self.magic_calls = 0

    def __contains__(self, key: object) -> bool:
        self.magic_calls += 1
        return super().__contains__(key)

    def __iter__(self):
        self.magic_calls += 1
        return super().__iter__()

    def keys(self):
        self.magic_calls += 1
        return super().keys()

    def items(self):
        self.magic_calls += 1
        return super().items()

    def __bool__(self) -> bool:
        self.magic_calls += 1
        return super().__bool__()


class _WorkspaceRunBindingSubclass(WorkspaceRunBinding):
    pass


class _TenantContextSubclass(TenantContext):
    pass


class _HostileMapping(Mapping[str, object]):
    def __init__(
        self,
        values: Mapping[str, object],
        *,
        truthy: bool,
    ) -> None:
        self._values = dict(values)
        self._truthy = truthy
        self.calls = {
            "bool": 0,
            "len": 0,
            "iter": 0,
            "getitem": 0,
            "keys": 0,
            "items": 0,
            "eq": 0,
            "str": 0,
            "repr": 0,
        }

    def __bool__(self) -> bool:
        self.calls["bool"] += 1
        return self._truthy

    def __len__(self) -> int:
        self.calls["len"] += 1
        return len(self._values)

    def __iter__(self):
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

    def __eq__(self, other: object) -> bool:
        self.calls["eq"] += 1
        return other is self

    def __str__(self) -> str:
        self.calls["str"] += 1
        return "_HostileMapping(<redacted>)"

    def __repr__(self) -> str:
        self.calls["repr"] += 1
        return "_HostileMapping(<redacted>)"

    def assert_unused(self) -> None:
        assert self.calls == {
            "bool": 0,
            "len": 0,
            "iter": 0,
            "getitem": 0,
            "keys": 0,
            "items": 0,
            "eq": 0,
            "str": 0,
            "repr": 0,
        }


class _TenantStorageDescriptorProbe:
    def __init__(self) -> None:
        self.storage_reads = 0

    @property
    def __dict__(self) -> dict[str, object]:
        self.storage_reads += 1
        raise AssertionError("tenant storage descriptor must not execute")


def _assert_magic_methods_unused(probe: _MagicMethodProbe) -> None:
    assert probe.calls == {
        "eq": 0,
        "bool": 0,
        "str": 0,
        "repr": 0,
    }


def _binding_values() -> dict[str, str]:
    return {
        "installation_scope_id": "ins_test",
        "tenant_id": "community-local",
        "workspace_id": "wsp_test",
        "project_id": "crm",
        "profile_key": "crm",
        "agent_instance_id": "agi_crm",
    }


def _plain_binding() -> WorkspaceRunBinding:
    return WorkspaceRunBinding(**_binding_values())


def _trusted_binding() -> WorkspaceRunBinding:
    return _trusted_workspace_run_binding(**_binding_values())


def _trusted_binding_with(**changes: str) -> WorkspaceRunBinding:
    values = _binding_values()
    values.update(changes)
    return _trusted_workspace_run_binding(**values)


def _clear_workspace_projections(ctx: RunContext) -> None:
    for field_name in (
        "installation_scope_id",
        "workspace_id",
        "profile_key",
        "agent_instance_id",
    ):
        object.__setattr__(ctx, field_name, "")


def _closure_record_store(
    function: object,
    *,
    object_id: int,
    record_type: type[object],
) -> dict[int, object]:
    closure = getattr(function, "__closure__", None)
    assert type(closure) is tuple
    matches: list[dict[int, object]] = []
    for cell in closure:
        contents = cell.cell_contents
        if type(contents) is dict and type(contents.get(object_id)) is record_type:
            matches.append(contents)
    assert len(matches) == 1
    return matches[0]


def _closure_anchor_store(
    function: object,
    *,
    object_id: int,
    record: object,
) -> dict[int, tuple[object, ...]]:
    closure = getattr(function, "__closure__", None)
    assert type(closure) is tuple
    matches: list[dict[int, tuple[object, ...]]] = []
    for cell in closure:
        contents = cell.cell_contents
        if type(contents) is not dict:
            continue
        candidate = contents.get(object_id)
        if type(candidate) is tuple and candidate and candidate[0] is record:
            matches.append(contents)
    assert len(matches) == 1
    return matches[0]


def _changed_binding_value(field_name: str) -> str:
    if field_name in {"project_id", "profile_key"}:
        return "erp"
    return f"{_binding_values()[field_name]}-changed"


def _context(
    binding: WorkspaceRunBinding,
    **updates,
) -> RunContext:
    values = {
        "run_id": "run-1",
        "thread_id": "thread-1",
        "request_id": "request-1",
        "trace_id": "trace-1",
        "identity": Identity(user_id="user-1"),
        "tenant_id": binding.tenant_id,
        "tenant": TenantContext(
            tenant_id=binding.tenant_id,
            source="identity",
        ),
        "project": binding.project_id,
        "workspace_binding": binding,
    }
    values.update(updates)
    return RunContext(**values)


def _context_input(binding: WorkspaceRunBinding) -> dict[str, object]:
    return {
        "run_id": "run-1",
        "thread_id": "thread-1",
        "request_id": "request-1",
        "trace_id": "trace-1",
        "identity": Identity(user_id="user-1"),
        "tenant_id": binding.tenant_id,
        "tenant": TenantContext(
            tenant_id=binding.tenant_id,
            source="identity",
        ),
        "project": binding.project_id,
        "workspace_binding": binding,
    }


def test_runtime_trusted_binding_has_exact_frozen_public_contract() -> None:
    binding = _trusted_binding()

    assert binding.runtime_trusted is True
    assert binding.model_dump() == _binding_values()
    assert set(WorkspaceRunBinding.model_fields) == set(_binding_values())
    assert "_runtime_trusted" not in binding.model_dump()
    copied = binding.model_copy()
    assert copied is not binding
    assert copied.runtime_trusted is True
    assert copied.model_dump() == binding.model_dump()

    with pytest.raises(WorkspaceBindingError) as assignment:
        binding.workspace_id = "wsp_other"  # type: ignore[misc]
    assert assignment.value.code == "WORKSPACE_BINDING_IMMUTABLE"
    with pytest.raises(WorkspaceBindingError) as caught:
        binding.model_copy(update={"workspace_id": "wsp_other"})
    assert caught.value.code == "WORKSPACE_BINDING_IMMUTABLE"


@pytest.mark.parametrize("field_name", tuple(_binding_values()))
@pytest.mark.parametrize(
    "mutation_kind",
    ("dict_item", "whole_dict", "object_setattr"),
)
def test_each_force_mutated_exact_string_field_loses_runtime_trust(
    field_name: str,
    mutation_kind: str,
) -> None:
    binding = _trusted_binding()
    ctx = _context(binding)
    changed = _changed_binding_value(field_name)

    if mutation_kind == "dict_item":
        binding.__dict__[field_name] = changed
    elif mutation_kind == "whole_dict":
        replacement = dict(binding.__dict__)
        replacement[field_name] = changed
        object.__setattr__(binding, "__dict__", replacement)
    else:
        object.__setattr__(binding, field_name, changed)

    assert binding.runtime_trusted is False
    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.require_workspace_binding()
    assert caught.value.code == "WORKSPACE_BINDING_UNTRUSTED"
    assert "wsp_test" not in caught.value.message
    assert "agi_crm" not in caught.value.message


@pytest.mark.parametrize("field_name", tuple(_binding_values()))
def test_binding_field_proxy_loses_trust_without_magic_method_calls(
    field_name: str,
) -> None:
    binding = _trusted_binding()
    ctx = _context(binding)
    probe = _MagicMethodProbe(_binding_values()[field_name])
    binding.__dict__[field_name] = probe

    assert binding.runtime_trusted is False
    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.require_workspace_binding()
    assert caught.value.code == "WORKSPACE_BINDING_UNTRUSTED"
    _assert_magic_methods_unused(probe)


def test_binding_exact_class_is_part_of_runtime_trust() -> None:
    binding = _trusted_binding()
    object.__setattr__(binding, "__class__", _WorkspaceRunBindingSubclass)

    assert binding.runtime_trusted is False


@pytest.mark.parametrize(
    "layout_mutation",
    (
        "replace_public_storage",
        "extra_public_field",
        "replace_private_storage",
        "change_private_value",
        "pydantic_extra",
        "fields_set",
    ),
)
def test_binding_pydantic_storage_layout_drift_loses_trust(
    layout_mutation: str,
) -> None:
    binding = _trusted_binding()

    if layout_mutation == "replace_public_storage":
        object.__setattr__(binding, "__dict__", dict(binding.__dict__))
    elif layout_mutation == "extra_public_field":
        binding.__dict__["unexpected"] = "value"
    elif layout_mutation == "replace_private_storage":
        object.__setattr__(
            binding,
            "__pydantic_private__",
            {"_runtime_trusted": False},
        )
    elif layout_mutation == "change_private_value":
        binding.__pydantic_private__["_runtime_trusted"] = True
    elif layout_mutation == "pydantic_extra":
        object.__setattr__(binding, "__pydantic_extra__", {})
    else:
        binding.__pydantic_fields_set__.remove("workspace_id")

    assert binding.runtime_trusted is False


def test_binding_storage_proxy_is_rejected_without_magic_method_calls() -> None:
    binding = _trusted_binding()
    probe = _MagicMethodProbe("unexpected")
    binding.__dict__[probe] = "value"

    assert binding.runtime_trusted is False
    _assert_magic_methods_unused(probe)


def test_tampered_binding_model_copy_requires_current_runtime_trust() -> None:
    binding = _trusted_binding()
    binding.__dict__["workspace_id"] = "wsp_changed"

    with pytest.raises(WorkspaceBindingError) as caught:
        binding.model_copy()

    assert caught.value.code == "WORKSPACE_BINDING_UNTRUSTED"


@pytest.mark.parametrize("field_name", tuple(_binding_values()))
def test_binding_requires_strict_string_fields(field_name: str) -> None:
    values = _binding_values()
    values[field_name] = 7  # type: ignore[assignment]

    with pytest.raises(ValidationError):
        WorkspaceRunBinding(**values)


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    (
        ("tenant_id", ""),
        ("tenant_id", " tenant"),
        ("workspace_id", "workspace "),
        ("agent_instance_id", "agent\nid"),
        ("installation_scope_id", "x" * 257),
        ("project_id", "CRM"),
        ("profile_key", "crm.profile"),
    ),
)
def test_binding_rejects_noncanonical_or_unsafe_text(
    field_name: str,
    invalid_value: str,
) -> None:
    values = _binding_values()
    values[field_name] = invalid_value

    with pytest.raises(ValidationError):
        WorkspaceRunBinding(**values)


def test_binding_forbids_extra_fields() -> None:
    with pytest.raises(ValidationError):
        WorkspaceRunBinding(
            **_binding_values(),
            status="enabled",  # type: ignore[call-arg]
        )


def test_ordinary_construction_and_json_roundtrip_do_not_create_trust() -> None:
    plain = _plain_binding()
    assert plain.runtime_trusted is False

    diagnostic = _context(plain)
    with pytest.raises(WorkspaceBindingError) as plain_error:
        diagnostic.require_workspace_binding()
    assert plain_error.value.code == "WORKSPACE_BINDING_UNTRUSTED"

    trusted = _trusted_binding()
    restored = WorkspaceRunBinding.model_validate_json(trusted.model_dump_json())
    assert restored.model_dump() == trusted.model_dump()
    assert restored.runtime_trusted is False
    with pytest.raises(WorkspaceBindingError) as restored_error:
        _context(restored).require_workspace_binding()
    assert restored_error.value.code == "WORKSPACE_BINDING_UNTRUSTED"


def test_assignment_and_model_construct_cannot_forge_runtime_trust() -> None:
    plain = _plain_binding()

    with pytest.raises(WorkspaceBindingError) as assignment:
        plain._runtime_trusted = True
    assert assignment.value.code == "WORKSPACE_BINDING_IMMUTABLE"

    # Pydantic private state is mutable by design, so runtime trust must not
    # depend on the value stored there.
    plain.__pydantic_private__["_runtime_trusted"] = True
    assert plain.runtime_trusted is False

    constructed = WorkspaceRunBinding.model_construct(
        **_binding_values(),
        _runtime_trusted=True,
    )
    assert constructed.runtime_trusted is False
    with pytest.raises(WorkspaceBindingError) as caught:
        _context(constructed).require_workspace_binding()
    assert caught.value.code == "WORKSPACE_BINDING_UNTRUSTED"


def test_python_copy_and_pickle_roundtrip_do_not_restore_runtime_trust() -> None:
    trusted = _trusted_binding()
    restored_bindings = (
        copy.copy(trusted),
        copy.deepcopy(trusted),
        pickle.loads(pickle.dumps(trusted)),
    )

    for restored in restored_bindings:
        assert restored is not trusted
        assert restored.model_dump() == trusted.model_dump()
        assert restored.runtime_trusted is False
        with pytest.raises(WorkspaceBindingError) as caught:
            _context(restored).require_workspace_binding()
        assert caught.value.code == "WORKSPACE_BINDING_UNTRUSTED"

    assert trusted.runtime_trusted is True


def test_runtime_trust_identity_registration_is_weakly_released() -> None:
    binding = _trusted_binding()
    object_id = id(binding)
    binding_reference = weakref.ref(binding)

    assert object_id in context_module._RUNTIME_TRUSTED_BINDINGS
    del binding
    gc.collect()

    assert binding_reference() is None
    assert object_id not in context_module._RUNTIME_TRUSTED_BINDINGS


def test_runtime_trust_record_is_typed_digest_only_and_redacted() -> None:
    binding = _trusted_binding()
    record = context_module._RUNTIME_TRUSTED_BINDINGS[id(binding)]
    rendered = repr(record)

    assert type(record.pid) is int
    assert type(record.reference) is weakref.ReferenceType
    assert record.reference() is binding
    assert type(record.type_tag) is bytes
    assert type(record.fingerprint) is bytes
    assert len(record.fingerprint) == 32
    assert rendered == "WorkspaceBindingTrustRecord(<redacted>)"
    for sensitive in _binding_values().values():
        assert sensitive not in rendered
    assert record.fingerprint.hex() not in rendered


def test_runtime_trust_rejects_force_mutated_record_resigned_to_binding() -> None:
    binding = _trusted_binding()
    record = context_module._RUNTIME_TRUSTED_BINDINGS[id(binding)]
    original_workspace_id = binding.__dict__["workspace_id"]
    original_fingerprint = record.fingerprint

    try:
        binding.__dict__["workspace_id"] = "wsp_force_mutated"
        snapshot = context_module._workspace_binding_snapshot(binding)
        assert snapshot is not None
        object.__setattr__(record, "fingerprint", snapshot.fingerprint)

        assert binding.runtime_trusted is False
    finally:
        binding.__dict__["workspace_id"] = original_workspace_id
        object.__setattr__(record, "fingerprint", original_fingerprint)


def test_runtime_trust_rejects_replacement_record_with_identical_fields() -> None:
    binding = _trusted_binding()
    object_id = id(binding)
    original_record = context_module._RUNTIME_TRUSTED_BINDINGS[object_id]
    replacement_record = copy.copy(original_record)
    assert replacement_record is not original_record

    try:
        context_module._RUNTIME_TRUSTED_BINDINGS[object_id] = replacement_record
        assert binding.runtime_trusted is False
    finally:
        context_module._RUNTIME_TRUSTED_BINDINGS[object_id] = original_record


def test_runtime_trust_rejects_old_record_replay_after_observed_replacement() -> None:
    binding = _trusted_binding()
    object_id = id(binding)
    original_record = context_module._RUNTIME_TRUSTED_BINDINGS[object_id]
    other_binding = _trusted_binding()
    other_record = context_module._RUNTIME_TRUSTED_BINDINGS[id(other_binding)]

    try:
        context_module._RUNTIME_TRUSTED_BINDINGS[object_id] = other_record
        assert binding.runtime_trusted is False

        context_module._RUNTIME_TRUSTED_BINDINGS[object_id] = original_record
        assert binding.runtime_trusted is False
    finally:
        context_module._RUNTIME_TRUSTED_BINDINGS[object_id] = original_record


def test_runtime_trust_rejects_pid_change_and_pid_equality_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    binding = _trusted_binding()
    real_pid = os.getpid()

    monkeypatch.setattr(context_module.os, "getpid", lambda: real_pid + 1)
    assert binding.runtime_trusted is False

    probe = _MagicMethodProbe(real_pid)
    monkeypatch.setattr(context_module.os, "getpid", lambda: probe)
    assert binding.runtime_trusted is False
    _assert_magic_methods_unused(probe)


def test_weakref_cleanup_does_not_remove_a_replacement_record() -> None:
    binding = _trusted_binding()
    object_id = id(binding)
    old_reference = weakref.ref(binding)
    replacement = _trusted_binding()
    replacement_record = context_module._RUNTIME_TRUSTED_BINDINGS[id(replacement)]
    context_module._RUNTIME_TRUSTED_BINDINGS[object_id] = replacement_record

    try:
        del binding
        gc.collect()

        assert old_reference() is None
        assert context_module._RUNTIME_TRUSTED_BINDINGS[object_id] is replacement_record
    finally:
        context_module._RUNTIME_TRUSTED_BINDINGS.pop(object_id, None)


def test_binding_metrics_use_only_fixed_stage_reason_and_key_class() -> None:
    before_rejections, before_shadows = workspace_binding_metrics_snapshot()

    with pytest.raises(WorkspaceBindingError):
        _context(_plain_binding()).require_workspace_binding(stage="tool_gate")
    with pytest.raises(WorkspaceBindingError):
        _context(
            _trusted_binding(),
            state={"workspace_id": "wsp_test"},
        ).require_workspace_binding(stage="model_gate")

    after_rejections, after_shadows = workspace_binding_metrics_snapshot()
    assert after_rejections[("tool_gate", "untrusted")] == (
        before_rejections.get(("tool_gate", "untrusted"), 0) + 1
    )
    assert after_rejections[("model_gate", "state_shadowed")] == (
        before_rejections.get(("model_gate", "state_shadowed"), 0) + 1
    )
    assert after_shadows["scope"] == before_shadows.get("scope", 0) + 1
    assert "wsp_test" not in repr((after_rejections, after_shadows))

    with pytest.raises(ValueError):
        record_workspace_binding_rejection(
            stage="tenant-id-from-request",
            code="WORKSPACE_BINDING_MISMATCH",
        )


def test_bound_context_projects_fields_and_requires_same_binding() -> None:
    binding = _trusted_binding()
    ctx = _context(binding)

    scope = ctx.require_workspace_binding()
    assert scope.binding_proof is binding
    assert ctx.installation_scope_id == binding.installation_scope_id
    assert ctx.workspace_id == binding.workspace_id
    assert ctx.profile_key == binding.profile_key
    assert ctx.agent_instance_id == binding.agent_instance_id


@pytest.mark.parametrize(
    "field_name",
    (
        "tenant_id",
        "project",
        "installation_scope_id",
        "workspace_id",
        "profile_key",
        "agent_instance_id",
    ),
)
def test_bound_context_projection_proxy_is_rejected_without_magic_calls(
    field_name: str,
) -> None:
    binding = _trusted_binding()
    ctx = _context(binding)
    expected = {
        "tenant_id": binding.tenant_id,
        "project": binding.project_id,
        "installation_scope_id": binding.installation_scope_id,
        "workspace_id": binding.workspace_id,
        "profile_key": binding.profile_key,
        "agent_instance_id": binding.agent_instance_id,
    }[field_name]
    probe = _MagicMethodProbe(expected)
    ctx.__dict__[field_name] = probe

    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.require_workspace_binding()

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"
    _assert_magic_methods_unused(probe)


def test_bound_context_tenant_proxy_is_rejected_without_magic_calls() -> None:
    binding = _trusted_binding()
    ctx = _context(binding)
    probe = _MagicMethodProbe(binding.tenant_id)
    ctx.tenant.__dict__["tenant_id"] = probe

    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.require_workspace_binding()

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"
    _assert_magic_methods_unused(probe)


def test_bound_context_requires_exact_tenant_context_class() -> None:
    binding = _trusted_binding()
    ctx = _context(binding)
    ctx.__dict__["tenant"] = _TenantContextSubclass(
        tenant_id=binding.tenant_id,
        source="identity",
    )

    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.require_workspace_binding()

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"


def test_bound_context_requires_exact_state_dict_without_calling_subclass() -> None:
    ctx = _context(_trusted_binding())
    hostile_state = _HostileDict()
    ctx.__dict__["state"] = hostile_state

    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.require_workspace_binding()

    assert caught.value.code == "WORKSPACE_BINDING_STATE_SHADOWED"
    assert hostile_state.magic_calls == 0


@pytest.mark.parametrize("target_key", ("workspace_id", "profile_key"))
def test_bound_context_state_key_proxy_is_rejected_without_magic_calls(
    target_key: str,
) -> None:
    ctx = _context(_trusted_binding())
    probe = _MagicMethodProbe(target_key)
    ctx.state[probe] = "crm"

    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.require_workspace_binding()

    assert caught.value.code == "WORKSPACE_BINDING_STATE_SHADOWED"
    _assert_magic_methods_unused(probe)


@pytest.mark.parametrize("profile_field", ("profile_key", "agent_profile"))
def test_bound_context_state_profile_proxy_is_rejected_without_magic_calls(
    profile_field: str,
) -> None:
    binding = _trusted_binding()
    probe = _MagicMethodProbe(binding.profile_key)
    ctx = _context(binding, state={profile_field: probe})

    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.require_workspace_binding()

    assert caught.value.code == "WORKSPACE_BINDING_STATE_SHADOWED"
    _assert_magic_methods_unused(probe)


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    (
        ("tenant_id", "tenant-other"),
        (
            "tenant",
            TenantContext(tenant_id="tenant-other", source="identity"),
        ),
        ("project", "erp"),
        ("installation_scope_id", "ins_other"),
        ("workspace_id", "wsp_other"),
        ("profile_key", "erp"),
        ("agent_instance_id", "agi_other"),
    ),
)
def test_bound_context_rejects_every_projection_mismatch(
    field_name: str,
    invalid_value: object,
) -> None:
    with pytest.raises(WorkspaceBindingError) as caught:
        _context(_trusted_binding(), **{field_name: invalid_value})

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"
    assert "wsp_test" not in caught.value.message
    assert "agi_crm" not in caught.value.message


def test_bound_context_does_not_legacy_reconcile_default_tenant() -> None:
    binding = _trusted_binding()

    with pytest.raises(WorkspaceBindingError) as caught:
        RunContext(
            run_id="run-default",
            thread_id="thread-default",
            identity=Identity(user_id="user-1"),
            project=binding.project_id,
            workspace_binding=binding,
        )

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"


@pytest.mark.parametrize(
    "shadow",
    (
        {"tenant_id": "community-local"},
        {"workspace_id": "wsp_test"},
        {"agent_instance_id": "agi_crm"},
        {"installation_scope_id": "ins_test"},
        {"project_id": "crm"},
        {"workspace_binding": "forged"},
        {"profile_key": "erp"},
        {"agent_profile": "erp"},
    ),
)
def test_runtime_state_cannot_shadow_or_drift_binding(
    shadow: dict[str, str],
) -> None:
    ctx = _context(_trusted_binding(), state=shadow)

    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.require_workspace_binding()

    assert caught.value.code == "WORKSPACE_BINDING_STATE_SHADOWED"


def test_matching_profile_state_is_temporary_compatibility_only() -> None:
    binding = _trusted_binding()
    ctx = _context(
        binding,
        state={"profile_key": "crm", "agent_profile": "crm"},
    )

    scope = ctx.require_workspace_binding()
    assert scope.binding_proof is binding


@pytest.mark.parametrize(
    "field_name",
    (
        "workspace_binding",
        "installation_scope_id",
        "workspace_id",
        "profile_key",
        "agent_instance_id",
        "tenant_id",
        "tenant",
        "project",
    ),
)
def test_bound_scope_fields_are_immutable_after_construction(
    field_name: str,
) -> None:
    ctx = _context(_trusted_binding())

    with pytest.raises(WorkspaceBindingError) as caught:
        setattr(ctx, field_name, None)

    assert caught.value.code == "WORKSPACE_BINDING_IMMUTABLE"


def test_nested_tenant_tamper_is_caught_by_runtime_require() -> None:
    ctx = _context(_trusted_binding())
    ctx.tenant.tenant_id = "tenant-other"

    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.require_workspace_binding()

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"


def test_bound_copy_and_child_derivation_preserve_source_proof() -> None:
    binding = _trusted_binding()
    parent = _context(
        binding,
        state={"profile_key": "crm", "agent_profile": "crm"},
    )

    copied = parent.model_copy(
        update={
            "run_id": "run-2",
            "state": {"profile_key": "crm", "agent_profile": "crm"},
        }
    )
    child = parent.derive_child(
        run_id="run-child",
        state={"profile_key": "crm", "agent_profile": "crm"},
    )

    assert copied.workspace_binding is binding
    assert child.workspace_binding is binding
    assert copied.require_workspace_binding().binding_proof is binding
    assert child.require_workspace_binding().binding_proof is binding


def test_optional_workspace_binding_distinguishes_initial_modes() -> None:
    binding = _trusted_binding()
    bound = _context(binding)
    unbound = RunContext(
        run_id="ordinary",
        thread_id="ordinary",
        identity=Identity(user_id="user-1"),
        tenant_id="tenant-a",
        project="biao",
    )

    assert bound.optional_workspace_binding().binding_proof is binding
    assert unbound.optional_workspace_binding() is None


@pytest.mark.parametrize(
    "mutation",
    (
        "proof_only",
        "proof_and_projections",
        "same_trusted_replacement",
        "different_trusted_replacement",
    ),
)
def test_bound_context_origin_rejects_binding_downgrade_or_replacement(
    mutation: str,
) -> None:
    ctx = _context(_trusted_binding())
    ctx.require_workspace_binding()

    if mutation in {"proof_only", "proof_and_projections"}:
        object.__setattr__(ctx, "workspace_binding", None)
        if mutation == "proof_and_projections":
            _clear_workspace_projections(ctx)
    else:
        replacement = (
            _trusted_binding()
            if mutation == "same_trusted_replacement"
            else _trusted_binding_with(workspace_id="wsp_replacement")
        )
        object.__setattr__(ctx, "workspace_binding", replacement)
        if mutation == "different_trusted_replacement":
            object.__setattr__(ctx, "workspace_id", replacement.workspace_id)

    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.optional_workspace_binding()

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"


def test_initial_unbound_context_cannot_gain_binding_authority() -> None:
    ctx = RunContext(
        run_id="ordinary",
        thread_id="ordinary",
        identity=Identity(user_id="user-1"),
        tenant_id="community-local",
        tenant=TenantContext(tenant_id="community-local", source="test"),
        project="crm",
    )
    binding = _trusted_binding()
    object.__setattr__(ctx, "workspace_binding", binding)
    object.__setattr__(ctx, "installation_scope_id", binding.installation_scope_id)
    object.__setattr__(ctx, "workspace_id", binding.workspace_id)
    object.__setattr__(ctx, "profile_key", binding.profile_key)
    object.__setattr__(ctx, "agent_instance_id", binding.agent_instance_id)

    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.optional_workspace_binding()

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"


@pytest.mark.parametrize("operation", ("model_copy", "derive_child"))
def test_damaged_bound_context_cannot_create_a_legacy_derivative(
    operation: str,
) -> None:
    ctx = _context(_trusted_binding())
    object.__setattr__(ctx, "workspace_binding", None)
    _clear_workspace_projections(ctx)

    with pytest.raises(WorkspaceBindingError) as caught:
        if operation == "model_copy":
            ctx.model_copy(update={"run_id": "copy"})
        else:
            ctx.derive_child(run_id="child", state={})

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"


def test_unregistered_run_context_reconstructions_fail_closed() -> None:
    bound = _context(_trusted_binding())
    reconstructed = (
        copy.copy(bound),
        copy.deepcopy(bound),
        pickle.loads(pickle.dumps(bound)),
        RunContext.model_construct(**bound.__dict__),
        object.__new__(RunContext),
    )

    for ctx in reconstructed:
        with pytest.raises(WorkspaceBindingError) as caught:
            ctx.optional_workspace_binding()
        assert caught.value.code in {
            "WORKSPACE_BINDING_MISMATCH",
            "WORKSPACE_BINDING_UNTRUSTED",
        }


@pytest.mark.parametrize("bound", (False, True), ids=("unbound", "bound"))
def test_run_context_json_reconstruction_cannot_gain_provenance(
    bound: bool,
) -> None:
    source = (
        _context(_trusted_binding())
        if bound
        else RunContext(
            run_id="ordinary",
            thread_id="ordinary",
            identity=Identity(user_id="user-1"),
            tenant_id="tenant-a",
            project="biao",
        )
    )

    with pytest.raises((ValidationError, WorkspaceBindingError)):
        RunContext.model_validate_json(source.model_dump_json())


def test_bound_origin_stays_immutable_after_proof_removal() -> None:
    ctx = _context(_trusted_binding())
    object.__setattr__(ctx, "workspace_binding", None)
    _clear_workspace_projections(ctx)

    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.project = "erp"

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"


def test_run_context_origin_record_is_digest_only_and_weakly_released() -> None:
    ctx = _context(_trusted_binding())
    object_id = id(ctx)
    reference = weakref.ref(ctx)
    record_store = _closure_record_store(
        context_module._resolve_run_context_origin,
        object_id=object_id,
        record_type=context_module._RunContextOriginRecord,
    )
    record = record_store[object_id]
    rendered = repr(record)

    assert type(record.context_reference) is weakref.ReferenceType
    assert record.context_reference() is ctx
    assert type(record.fingerprint) is bytes
    assert len(record.fingerprint) == 32
    assert rendered == "RunContextOriginRecord(<redacted>)"
    for sensitive in _binding_values().values():
        assert sensitive not in rendered

    del ctx
    gc.collect()
    assert reference() is None
    _context(_trusted_binding()).optional_workspace_binding()
    assert object_id not in record_store


@pytest.mark.parametrize(
    ("field_name", "replacement"),
    (
        ("pid", -1),
        ("mode_tag", b"unbound"),
        ("binding_id", 0),
        ("fingerprint", b"\x00" * 32),
        ("nonce", b"\x00" * 32),
        ("seal", b"\x00" * 32),
    ),
)
def test_run_context_origin_record_damage_fails_closed(
    field_name: str,
    replacement: object,
) -> None:
    ctx = _context(_trusted_binding())
    record_store = _closure_record_store(
        context_module._resolve_run_context_origin,
        object_id=id(ctx),
        record_type=context_module._RunContextOriginRecord,
    )
    record = record_store[id(ctx)]
    object.__setattr__(record, field_name, replacement)

    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.optional_workspace_binding()

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"


def test_run_context_origin_record_replacement_and_replay_fail_closed() -> None:
    ctx = _context(_trusted_binding())
    object_id = id(ctx)
    record_store = _closure_record_store(
        context_module._resolve_run_context_origin,
        object_id=object_id,
        record_type=context_module._RunContextOriginRecord,
    )
    original_record = record_store[object_id]
    record_store[object_id] = copy.copy(original_record)

    with pytest.raises(WorkspaceBindingError):
        ctx.optional_workspace_binding()

    record_store[object_id] = original_record
    with pytest.raises(WorkspaceBindingError) as replay:
        ctx.optional_workspace_binding()
    assert replay.value.code == "WORKSPACE_BINDING_MISMATCH"


def test_missing_run_context_origin_record_cannot_be_reregistered() -> None:
    ctx = _context(_trusted_binding())
    object_id = id(ctx)
    record_store = _closure_record_store(
        context_module._resolve_run_context_origin,
        object_id=object_id,
        record_type=context_module._RunContextOriginRecord,
    )
    record_store.pop(object_id)

    with pytest.raises(WorkspaceBindingError) as missing:
        ctx.optional_workspace_binding()
    assert missing.value.code == "WORKSPACE_BINDING_MISMATCH"

    with pytest.raises(WorkspaceBindingError) as reregistered:
        context_module._register_run_context_origin(ctx, _trusted_binding())
    assert reregistered.value.code == "WORKSPACE_BINDING_MISMATCH"


def test_run_context_origin_anchor_replacement_and_replay_fail_closed() -> None:
    ctx = _context(_trusted_binding())
    object_id = id(ctx)
    record_store = _closure_record_store(
        context_module._resolve_run_context_origin,
        object_id=object_id,
        record_type=context_module._RunContextOriginRecord,
    )
    record = record_store[object_id]
    anchor_store = _closure_anchor_store(
        context_module._resolve_run_context_origin,
        object_id=object_id,
        record=record,
    )
    original_anchor = anchor_store[object_id]
    anchor_store[object_id] = tuple([*original_anchor])
    assert anchor_store[object_id] is not original_anchor

    with pytest.raises(WorkspaceBindingError):
        ctx.optional_workspace_binding()

    anchor_store[object_id] = original_anchor
    with pytest.raises(WorkspaceBindingError) as replay:
        ctx.optional_workspace_binding()
    assert replay.value.code == "WORKSPACE_BINDING_MISMATCH"


def test_run_context_origin_record_proxy_rejects_without_magic_calls() -> None:
    ctx = _context(_trusted_binding())
    record_store = _closure_record_store(
        context_module._resolve_run_context_origin,
        object_id=id(ctx),
        record_type=context_module._RunContextOriginRecord,
    )
    record = record_store[id(ctx)]
    probe = _MagicMethodProbe(record.pid)
    object.__setattr__(record, "pid", probe)

    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.optional_workspace_binding()

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"
    _assert_magic_methods_unused(probe)


def test_run_context_origin_rejects_cross_context_record() -> None:
    first = _context(_trusted_binding())
    second = _context(_trusted_binding())
    first_store = _closure_record_store(
        context_module._resolve_run_context_origin,
        object_id=id(first),
        record_type=context_module._RunContextOriginRecord,
    )
    second_store = _closure_record_store(
        context_module._resolve_run_context_origin,
        object_id=id(second),
        record_type=context_module._RunContextOriginRecord,
    )
    assert first_store is second_store
    first_store[id(first)] = second_store[id(second)]

    with pytest.raises(WorkspaceBindingError) as caught:
        first.optional_workspace_binding()

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"
    assert second.optional_workspace_binding().binding_proof is second.workspace_binding


def test_run_context_origin_rejects_pid_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = _context(_trusted_binding())
    real_pid = os.getpid()
    monkeypatch.setattr(context_module.os, "getpid", lambda: real_pid + 1)

    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.optional_workspace_binding()

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"


def test_run_context_origin_cannot_be_registered_twice_with_new_proof() -> None:
    ctx = _context(_trusted_binding())
    replacement = _trusted_binding()

    with pytest.raises(WorkspaceBindingError) as caught:
        context_module._register_run_context_origin(ctx, replacement)

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"
    assert ctx.optional_workspace_binding().binding_proof is ctx.workspace_binding


@pytest.mark.parametrize(
    "update",
    (
        {"workspace_id": "wsp_other"},
        {"project": "erp"},
        {"tenant_id": "tenant-other"},
        {"identity": Identity(user_id="user-other")},
    ),
)
def test_bound_model_copy_rejects_scope_or_identity_updates(
    update: dict[str, object],
) -> None:
    with pytest.raises(WorkspaceBindingError) as caught:
        _context(_trusted_binding()).model_copy(update=update)

    assert caught.value.code == "WORKSPACE_BINDING_IMMUTABLE"


def test_bound_model_copy_rejects_deep_copy_and_shadow_state() -> None:
    ctx = _context(_trusted_binding())

    with pytest.raises(WorkspaceBindingError) as deep_error:
        ctx.model_copy(deep=True)
    assert deep_error.value.code == "WORKSPACE_BINDING_IMMUTABLE"

    with pytest.raises(WorkspaceBindingError) as state_error:
        ctx.model_copy(update={"state": {"workspace_id": "wsp_test"}})
    assert state_error.value.code == "WORKSPACE_BINDING_STATE_SHADOWED"


def test_unbound_copy_cannot_gain_workspace_projection_without_binding() -> None:
    ordinary = RunContext(
        run_id="ordinary",
        thread_id="ordinary",
        identity=Identity(user_id="user-1"),
        project="biao",
    )

    with pytest.raises(WorkspaceBindingError) as caught:
        ordinary.model_copy(update={"workspace_id": "wsp_forged"})

    assert caught.value.code == "WORKSPACE_BINDING_IMMUTABLE"


def test_unbound_enterprise_and_legacy_contexts_remain_compatible() -> None:
    ordinary = RunContext(
        run_id="ordinary",
        thread_id="ordinary",
        identity=Identity(user_id="user-1"),
        tenant_id="tenant-a",
        project="biao",
    )
    ordinary.project = "yanchang"
    copied = ordinary.model_copy(
        update={"identity": Identity(user_id="user-2")},
        deep=True,
    )
    child = ordinary.derive_child(run_id="child", state={"allowed_tools": []})

    assert ordinary.tenant.tenant_id == "tenant-a"
    assert ordinary.project == "yanchang"
    assert copied.identity.user_id == "user-2"
    assert child.workspace_binding is None
    assert copied.optional_workspace_binding() is None
    assert child.optional_workspace_binding() is None
    with pytest.raises(WorkspaceBindingError) as caught:
        ordinary.require_workspace_binding()
    assert caught.value.code == "WORKSPACE_BINDING_REQUIRED"


def test_workspace_run_binding_repr_and_str_are_fully_redacted() -> None:
    binding = _trusted_binding()

    assert repr(binding) == "WorkspaceRunBinding(<redacted>)"
    assert str(binding) == "WorkspaceRunBinding(<redacted>)"
    for sensitive in _binding_values().values():
        assert sensitive not in repr(binding)
        assert sensitive not in str(binding)


def test_bound_run_context_repr_and_str_are_fully_redacted() -> None:
    ctx = _context(_trusted_binding())

    assert repr(ctx) == "RunContext(<redacted>)"
    assert str(ctx) == "RunContext(<redacted>)"
    for sensitive in _binding_values().values():
        assert sensitive not in repr(ctx)
        assert sensitive not in str(ctx)


def test_workspace_binding_error_rejects_arbitrary_public_code() -> None:
    with pytest.raises(ValueError):
        WorkspaceBindingError(
            "TENANT_RAW_ATTACK_CODE",
            "tenant-raw-secret",
        )


@pytest.mark.parametrize("target", ("code", "message", "key_class"))
def test_workspace_binding_error_rejects_proxies_without_magic_calls(
    target: str,
) -> None:
    probes = {
        "code": _MagicMethodProbe("WORKSPACE_BINDING_MISMATCH"),
        "message": _MagicMethodProbe("safe-message"),
        "key_class": _MagicMethodProbe("scope"),
    }
    values: dict[str, Any] = {
        "code": "WORKSPACE_BINDING_MISMATCH",
        "message": "Workspace scope is invalid",
        "key_class": None,
    }
    values[target] = probes[target]

    with pytest.raises(ValueError):
        WorkspaceBindingError(
            values["code"],
            values["message"],
            key_class=values["key_class"],
        )

    for probe in probes.values():
        _assert_magic_methods_unused(probe)


def test_workspace_binding_error_message_is_canonical_and_id_free() -> None:
    first = WorkspaceBindingError(
        "WORKSPACE_BINDING_MISMATCH",
        "tenant-raw-secret-one",
    )
    second = WorkspaceBindingError(
        "WORKSPACE_BINDING_MISMATCH",
        "workspace-raw-secret-two",
    )

    assert first.message == second.message
    assert str(first) == str(second)
    for sensitive in (
        "tenant-raw-secret-one",
        "workspace-raw-secret-two",
    ):
        assert sensitive not in first.message
        assert sensitive not in str(first)
        assert sensitive not in repr(first)


@pytest.mark.parametrize(
    ("field_name", "replacement"),
    (
        ("code", "WORKSPACE_BINDING_ARGUMENT_FORBIDDEN"),
        ("message", "tenant-raw-secret"),
        ("key_class", "scope"),
        ("args", ("tenant-raw-secret",)),
    ),
)
def test_workspace_binding_error_public_fields_are_immutable(
    field_name: str,
    replacement: object,
) -> None:
    error = WorkspaceBindingError(
        "WORKSPACE_BINDING_UNTRUSTED",
        "Workspace authority is unavailable",
    )

    with pytest.raises((AttributeError, TypeError, WorkspaceBindingError)):
        setattr(error, field_name, replacement)

    assert error.code == "WORKSPACE_BINDING_UNTRUSTED"
    assert "tenant-raw-secret" not in str(error)
    assert "tenant-raw-secret" not in repr(error)


def test_workspace_binding_error_force_damage_uses_safe_fallback() -> None:
    error = WorkspaceBindingError(
        "WORKSPACE_BINDING_UNTRUSTED",
        "Workspace authority is unavailable",
    )
    forced_values = {
        "code": "WORKSPACE_BINDING_ARGUMENT_FORBIDDEN",
        "message": "workspace-raw-secret",
        "key_class": "profile",
        "args": ("tenant-raw-secret",),
    }

    for field_name, replacement in forced_values.items():
        try:
            object.__setattr__(error, field_name, replacement)
        except (AttributeError, TypeError, WorkspaceBindingError):
            pass

    assert error.code == "WORKSPACE_BINDING_UNTRUSTED"
    assert error.key_class is None
    assert "workspace-raw-secret" not in error.message
    assert "workspace-raw-secret" not in str(error)
    assert "tenant-raw-secret" not in str(error)
    assert "workspace-raw-secret" not in repr(error)
    assert "tenant-raw-secret" not in repr(error)


def test_workspace_binding_error_record_code_force_mutation_uses_fallback() -> None:
    error = WorkspaceBindingError(
        "WORKSPACE_BINDING_MISMATCH",
        "Workspace scope is invalid",
        key_class="scope",
    )
    object_id = id(error)
    record_store = _closure_record_store(
        context_module._resolve_workspace_binding_error,
        object_id=object_id,
        record_type=context_module._WorkspaceBindingErrorRecord,
    )
    record = record_store[object_id]
    original_code = record.code

    try:
        object.__setattr__(
            record,
            "code",
            "WORKSPACE_BINDING_ARGUMENT_FORBIDDEN",
        )

        assert error.code == "WORKSPACE_BINDING_UNTRUSTED"
        assert error.key_class is None
        assert error.message == "Workspace run binding authority is unavailable"
    finally:
        object.__setattr__(record, "code", original_code)


def test_workspace_binding_error_resolve_returns_one_validated_record_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = WorkspaceBindingError(
        "WORKSPACE_BINDING_MISMATCH",
        "Workspace scope is invalid",
        key_class="scope",
    )
    record_store = _closure_record_store(
        context_module._resolve_workspace_binding_error,
        object_id=id(error),
        record_type=context_module._WorkspaceBindingErrorRecord,
    )
    record = record_store[id(error)]
    original_code = record.code
    original_key_class = record.key_class
    release_mutation = threading.Event()
    mutation_finished = threading.Event()
    worker_errors: list[BaseException] = []

    def mutate_after_validation() -> None:
        try:
            if not release_mutation.wait(timeout=2):
                raise AssertionError("error record mutation was not released")
            object.__setattr__(
                record,
                "code",
                "WORKSPACE_BINDING_ARGUMENT_FORBIDDEN",
            )
            object.__setattr__(record, "key_class", None)
        except BaseException as exc:
            worker_errors.append(exc)
        finally:
            mutation_finished.set()

    original_compare_digest = context_module.hmac.compare_digest
    comparison_count = 0

    def compare_then_release_mutation(left: object, right: object) -> bool:
        nonlocal comparison_count
        result = original_compare_digest(left, right)
        comparison_count += 1
        if comparison_count == 4:
            release_mutation.set()
            assert mutation_finished.wait(timeout=2)
        return result

    worker = threading.Thread(target=mutate_after_validation)
    worker.start()
    monkeypatch.setattr(
        context_module.hmac,
        "compare_digest",
        compare_then_release_mutation,
    )
    try:
        assert context_module._resolve_workspace_binding_error(error) == (
            original_code,
            original_key_class,
        )
        assert comparison_count == 4
        assert worker_errors == []
    finally:
        release_mutation.set()
        worker.join(timeout=2)
        object.__setattr__(record, "code", original_code)
        object.__setattr__(record, "key_class", original_key_class)

    assert not worker.is_alive()


def test_workspace_binding_error_subclass_definition_is_rejected() -> None:
    with pytest.raises(TypeError):

        class _ForbiddenWorkspaceBindingError(WorkspaceBindingError):
            @property
            def code(self) -> str:
                return "TENANT_RAW_ATTACK_CODE"


def test_workspace_binding_error_cannot_be_reinitialized() -> None:
    error = WorkspaceBindingError(
        "WORKSPACE_BINDING_MISMATCH",
        "Workspace scope is invalid",
        key_class="scope",
    )

    with pytest.raises(ValueError):
        error.__init__(
            "WORKSPACE_BINDING_ARGUMENT_FORBIDDEN",
            "Workspace scope arguments are not allowed",
        )

    assert error.code == "WORKSPACE_BINDING_MISMATCH"
    assert error.key_class == "scope"
    assert error.message == "Workspace run binding does not match trusted scope"
    assert error.args == ("Workspace run binding does not match trusted scope",)


@pytest.mark.parametrize("truthy", (False, True))
def test_binding_model_copy_rejects_custom_mapping_without_magic_calls(
    truthy: bool,
) -> None:
    binding = _trusted_binding()
    update = _HostileMapping(
        {"workspace_id": "wsp_other"},
        truthy=truthy,
    )

    with pytest.raises(WorkspaceBindingError) as caught:
        binding.model_copy(update=update)

    assert caught.value.code == "WORKSPACE_BINDING_IMMUTABLE"
    update.assert_unused()


@pytest.mark.parametrize("truthy", (False, True))
def test_bound_context_model_copy_rejects_custom_mapping_without_magic_calls(
    truthy: bool,
) -> None:
    ctx = _context(_trusted_binding())
    update = _HostileMapping(
        {"project": "erp"},
        truthy=truthy,
    )

    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.model_copy(update=update)

    assert caught.value.code == "WORKSPACE_BINDING_IMMUTABLE"
    update.assert_unused()


def test_run_context_model_validate_rejects_mapping_before_framework_reads() -> None:
    binding = _trusted_binding()
    raw = _HostileMapping(
        _context_input(binding),
        truthy=True,
    )

    with pytest.raises((WorkspaceBindingError, ValidationError)):
        RunContext.model_validate(raw)

    raw.assert_unused()


def test_tenant_exact_type_check_precedes_storage_descriptor_access() -> None:
    ctx = _context(_trusted_binding())
    probe = _TenantStorageDescriptorProbe()
    ctx.__dict__["tenant"] = probe

    with pytest.raises(WorkspaceBindingError) as caught:
        ctx.require_workspace_binding()

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"
    assert probe.storage_reads == 0


def test_binding_model_copy_without_update_returns_new_trusted_proof() -> None:
    binding = _trusted_binding()

    copied = binding.model_copy()

    assert type(copied) is WorkspaceRunBinding
    assert copied is not binding
    assert copied.runtime_trusted is True
    assert copied.model_dump() == binding.model_dump()


def test_binding_model_copy_rejects_deep_copy() -> None:
    with pytest.raises(WorkspaceBindingError) as caught:
        _trusted_binding().model_copy(deep=True)

    assert caught.value.code == "WORKSPACE_BINDING_IMMUTABLE"


def test_binding_model_copy_is_detached_from_source_force_mutation() -> None:
    binding = _trusted_binding()
    copied = binding.model_copy()
    original = copied.model_dump()

    binding.__dict__["tenant_id"] = "community-other"

    assert copied.model_dump() == original
    assert copied.runtime_trusted is True


def test_require_workspace_binding_returns_immutable_scope_snapshot() -> None:
    binding = _trusted_binding()
    scope = _context(binding).require_workspace_binding()

    assert type(scope).__name__ == "WorkspaceRunScopeSnapshot"
    assert scope.binding_proof is binding
    assert {
        field_name: getattr(scope, field_name) for field_name in _binding_values()
    } == _binding_values()
    assert repr(scope) == "WorkspaceRunScopeSnapshot(<redacted>)"
    assert str(scope) == "WorkspaceRunScopeSnapshot(<redacted>)"

    with pytest.raises((AttributeError, TypeError)):
        scope.tenant_id = "community-other"
    with pytest.raises((AttributeError, TypeError)):
        object.__setattr__(scope, "tenant_id", "community-other")


def test_scope_snapshot_is_detached_from_source_post_return_mutation() -> None:
    binding = _trusted_binding()
    ctx = _context(binding)
    scope = ctx.require_workspace_binding()
    expected = _binding_values()

    binding.__dict__["tenant_id"] = "community-other"
    ctx.__dict__["tenant_id"] = "community-other"
    ctx.tenant.__dict__["tenant_id"] = "community-other"

    assert {
        field_name: getattr(scope, field_name) for field_name in expected
    } == expected
    assert scope.binding_proof is binding


def test_concurrent_binding_and_context_toggle_cannot_change_resolved_snapshot() -> (
    None
):
    binding = _trusted_binding()
    ctx = _context(binding)
    mutate = threading.Event()
    mutated = threading.Event()
    worker_errors: list[BaseException] = []

    def toggle_source() -> None:
        try:
            if not mutate.wait(timeout=2):
                raise AssertionError("binding mutation was not released")
            binding.__dict__["tenant_id"] = "community-other"
            ctx.__dict__["tenant_id"] = "community-other"
            ctx.tenant.__dict__["tenant_id"] = "community-other"
        except BaseException as exc:
            worker_errors.append(exc)
        finally:
            mutated.set()

    worker = threading.Thread(target=toggle_source)
    worker.start()
    try:
        try:
            scope = ctx.require_workspace_binding()
        except WorkspaceBindingError as exc:
            assert exc.code in {
                "WORKSPACE_BINDING_UNTRUSTED",
                "WORKSPACE_BINDING_MISMATCH",
            }
            scope = None
        mutate.set()
        assert mutated.wait(timeout=2)
        worker.join(timeout=2)
        assert not worker.is_alive()
        assert worker_errors == []
        if scope is not None:
            assert {
                field_name: getattr(scope, field_name)
                for field_name in _binding_values()
            } == _binding_values()
            assert scope.binding_proof is binding
    finally:
        mutate.set()
        worker.join(timeout=2)
