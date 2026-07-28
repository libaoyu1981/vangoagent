from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import sqlite3
import threading
import time

import pytest

from app.persistence.workspace_sqlite_repo import (
    SQLiteWorkspaceControlRepository,
)
from app.workspaces.bootstrap import (
    COMMUNITY_BOOTSTRAP_IDEMPOTENCY_KEY,
    COMMUNITY_BOOTSTRAP_SUBJECT_ID,
    COMMUNITY_BOOTSTRAP_TENANT_ID,
    build_community_workspace_runtime,
    community_agent_catalog,
    community_quota_snapshot,
    resolve_community_bootstrap_tenant,
    validate_community_runtime_registry,
)
from app.workspaces.contracts import (
    ActorContext,
    AgentInstanceStatus,
    WorkspaceControlError,
)
from vango_harness.context import (
    Identity,
    RunContext,
    TenantContext,
    WorkspaceBindingError,
    WorkspaceRunBinding,
)


def _repository(tmp_path: Path) -> SQLiteWorkspaceControlRepository:
    return SQLiteWorkspaceControlRepository(tmp_path / "workspace-control.db")


def _runtime(
    repository: SQLiteWorkspaceControlRepository,
    *,
    config: dict | None = None,
):
    return build_community_workspace_runtime(
        repository=repository,
        config=config or {"yudao": {"auth_mode": "mock"}},
        edition="community",
        runtime_profile_projects={"crm": "crm", "erp": "erp", "mall": "mall"},
        runtime_enabled_profile_keys=("crm", "erp", "mall"),
    )


def _bound_context(binding: WorkspaceRunBinding) -> RunContext:
    return RunContext(
        run_id="run-bootstrap-test",
        thread_id="thread-bootstrap-test",
        identity=Identity(user_id="user-a"),
        tenant_id=binding.tenant_id,
        tenant=TenantContext(
            tenant_id=binding.tenant_id,
            source="authenticated",
        ),
        project=binding.project_id,
        workspace_binding=binding,
    )


def test_fixed_snapshot_and_catalog() -> None:
    snapshot = community_quota_snapshot()
    catalog = community_agent_catalog()

    assert snapshot.as_dict() == {
        "edition": "community",
        "max_workspaces": 1,
        "max_enabled_agent_instances": 3,
        "max_enabled_agents_per_workspace": 3,
    }
    assert catalog.as_dict() == {"crm": "crm", "erp": "erp", "mall": "mall"}


def test_mock_bootstrap_tenant_is_reserved_and_does_not_guess() -> None:
    assert (
        resolve_community_bootstrap_tenant({"yudao": {"auth_mode": "mock"}})
        == COMMUNITY_BOOTSTRAP_TENANT_ID
    )
    assert (
        resolve_community_bootstrap_tenant(
            {
                "workspace": {"bootstrap_tenant_id": "community-local"},
                "yudao": {"auth_mode": "mock", "tenant_id": "ignored"},
            }
        )
        == COMMUNITY_BOOTSTRAP_TENANT_ID
    )
    with pytest.raises(WorkspaceControlError) as caught:
        resolve_community_bootstrap_tenant(
            {
                "workspace": {"bootstrap_tenant_id": "from-request"},
                "yudao": {"auth_mode": "mock"},
            }
        )
    assert caught.value.code == "COMMUNITY_WORKSPACE_BOOTSTRAP_TENANT_CONFLICT"


def test_real_bootstrap_tenant_is_explicit_and_matches_yudao() -> None:
    with pytest.raises(WorkspaceControlError) as missing:
        resolve_community_bootstrap_tenant({"yudao": {"auth_mode": "real"}})
    assert missing.value.code == "COMMUNITY_WORKSPACE_TENANT_REQUIRED"

    with pytest.raises(WorkspaceControlError) as conflict:
        resolve_community_bootstrap_tenant(
            {
                "workspace": {"bootstrap_tenant_id": "tenant-a"},
                "yudao": {"auth_mode": "real", "tenant_id": "tenant-b"},
            }
        )
    assert conflict.value.code == "COMMUNITY_WORKSPACE_BOOTSTRAP_TENANT_CONFLICT"

    assert (
        resolve_community_bootstrap_tenant(
            {
                "workspace": {"bootstrap_tenant_id": " tenant-a "},
                "yudao": {"auth_mode": "real", "tenant_id": "tenant-a"},
            }
        )
        == "tenant-a"
    )


def test_bootstrap_rejects_unknown_auth_mode() -> None:
    with pytest.raises(WorkspaceControlError) as caught:
        resolve_community_bootstrap_tenant({"yudao": {"auth_mode": "automatic"}})
    assert caught.value.code == "COMMUNITY_WORKSPACE_AUTH_MODE_INVALID"


@pytest.mark.parametrize(
    ("bindings", "enabled"),
    [
        ({"crm": "crm", "erp": "erp"}, ("crm", "erp", "mall")),
        (
            {"crm": "crm", "erp": "erp", "mall": "mall", "biao": "biao"},
            ("crm", "erp", "mall"),
        ),
        (
            {"crm": "erp", "erp": "crm", "mall": "mall"},
            ("crm", "erp", "mall"),
        ),
        ({"crm": "crm", "erp": "erp", "mall": "mall"}, ("crm", "erp")),
        (
            {"crm": "crm", "erp": "erp", "mall": "mall"},
            ("crm", "erp", "biao"),
        ),
    ],
)
def test_runtime_registry_must_be_exact(
    bindings: dict[str, str],
    enabled: tuple[str, ...],
) -> None:
    with pytest.raises(WorkspaceControlError) as caught:
        validate_community_runtime_registry(
            profile_projects=bindings,
            enabled_profile_keys=enabled,
        )
    assert caught.value.code == "COMMUNITY_AGENT_RUNTIME_REGISTRY_MISMATCH"


def test_enterprise_runtime_is_disabled_without_repository_access() -> None:
    class _ExplodingRepository:
        def __getattr__(self, name: str):
            raise AssertionError(f"repository accessed: {name}")

    runtime = build_community_workspace_runtime(
        repository=_ExplodingRepository(),
        config={},
        edition="enterprise",
        runtime_profile_projects={},
        runtime_enabled_profile_keys=(),
    )

    assert runtime.enabled is False
    assert runtime.bootstrap() is None
    assert runtime.readiness() == {
        "ok": True,
        "edition": "enterprise",
        "workspace_runtime": {"enabled": False, "state": "disabled"},
    }


def test_runtime_rejects_unknown_build_edition() -> None:
    with pytest.raises(WorkspaceControlError) as caught:
        build_community_workspace_runtime(
            repository=None,
            config={},
            edition="communitty",
            runtime_profile_projects={},
            runtime_enabled_profile_keys=(),
        )
    assert caught.value.code == "WORKSPACE_EDITION_INVALID"


def test_bootstrap_creates_exact_aggregate_and_safe_readiness(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    runtime = _runtime(repository)

    result = runtime.bootstrap()

    assert result is not None
    assert result.workspace.slug == "community-default"
    assert result.workspace.tenant_id == COMMUNITY_BOOTSTRAP_TENANT_ID
    assert result.workspace.created_by == COMMUNITY_BOOTSTRAP_SUBJECT_ID
    assert {item.profile_key: item.project_id for item in result.agent_instances} == {
        "crm": "crm",
        "erp": "erp",
        "mall": "mall",
    }
    assert runtime.readiness() == {
        "ok": True,
        "edition": "community",
        "workspace": {
            "state": "ready",
            "current": 1,
            "limit": 1,
            "default_present": True,
        },
        "agents": {
            "enabled": 3,
            "limit": 3,
            "allowed_profile_keys": ["crm", "erp", "mall"],
        },
    }
    public_text = str(runtime.status_public())
    assert COMMUNITY_BOOTSTRAP_TENANT_ID not in public_text
    assert result.workspace.workspace_id not in public_text
    assert result.agent_instances[0].agent_instance_id not in public_text


def test_request_resolution_uses_bounded_state_checks_not_deep_integrity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = _repository(tmp_path)
    runtime = _runtime(repository)
    result = runtime.bootstrap()
    assert result is not None

    def deep_scan_must_not_run():
        raise AssertionError("request-path resolution invoked deep integrity scan")

    monkeypatch.setattr(
        runtime.service_required(), "integrity_report", deep_scan_must_not_run
    )
    actor = ActorContext(
        tenant_id=COMMUNITY_BOOTSTRAP_TENANT_ID,
        subject_id="user-a",
    )

    instances = runtime.list_profile_instances(actor)
    assert [item.profile_key for item in instances] == ["crm", "erp", "mall"]
    assert (
        runtime.agent_instance_id_for_profile(
            actor,
            profile_key="crm",
            workspace_id=result.workspace.workspace_id,
        )
        == instances[0].agent_instance_id
    )
    binding = runtime.resolve_enabled_binding(
        actor,
        project_id="crm",
        profile_key="crm",
    )
    assert (
        runtime.revalidate_persisted_binding(**binding.model_dump()).agent_instance_id
        == binding.agent_instance_id
    )


def test_sqlite_readiness_does_not_false_red_during_agent_toggle(
    tmp_path: Path,
) -> None:
    runtime = _runtime(_repository(tmp_path))
    result = runtime.bootstrap()
    assert result is not None
    service = runtime.service_required()
    actor = ActorContext(
        tenant_id=COMMUNITY_BOOTSTRAP_TENANT_ID,
        subject_id="toggle-user",
    )
    current = next(item for item in result.agent_instances if item.profile_key == "crm")
    started = threading.Event()
    finished = threading.Event()
    observations: list[dict] = []

    def mutate() -> None:
        nonlocal current
        started.set()
        try:
            for index in range(12):
                if current.status is AgentInstanceStatus.ENABLED:
                    current = service.disable_agent(
                        actor=actor,
                        idempotency_key=f"readiness-disable-{index}",
                        agent_instance_id=current.agent_instance_id,
                        expected_version=current.version,
                    )
                else:
                    current = service.enable_agent(
                        actor=actor,
                        idempotency_key=f"readiness-enable-{index}",
                        workspace_id=current.workspace_id,
                        profile_key=current.profile_key,
                        expected_version=current.version,
                    )
                time.sleep(0.001)
        finally:
            finished.set()

    def observe() -> None:
        assert started.wait(timeout=5)
        while not finished.is_set():
            observations.append(runtime.readiness())
        observations.extend(runtime.readiness() for _ in range(3))

    with ThreadPoolExecutor(max_workers=2) as executor:
        writer = executor.submit(mutate)
        reader = executor.submit(observe)
        writer.result()
        reader.result()

    assert observations
    assert all(item["ok"] is True for item in observations)
    assert all(item["agents"]["enabled"] in {2, 3} for item in observations)


def test_readiness_retry_budget_is_bounded_during_persistent_churn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = _runtime(_repository(tmp_path))
    runtime.bootstrap()
    service = runtime.service_required()
    original_get_quota = service.get_quota
    quota_read_count = 0

    def moving_quota():
        nonlocal quota_read_count
        quota = original_get_quota()
        assert quota is not None
        quota_read_count += 1
        return replace(quota, version=quota.version + quota_read_count)

    monkeypatch.setattr(service, "get_quota", moving_quota)

    status = runtime.readiness()

    assert quota_read_count == 32
    assert status["ok"] is False
    assert status["reason_code"] == "COMMUNITY_WORKSPACE_STATE_BUSY"

    quota_read_count = 0
    actor = ActorContext(
        tenant_id=COMMUNITY_BOOTSTRAP_TENANT_ID,
        subject_id="user-a",
    )
    with pytest.raises(WorkspaceControlError) as caught:
        runtime.resolve_enabled_binding(
            actor,
            project_id="crm",
            profile_key="crm",
        )

    assert quota_read_count == 8
    assert caught.value.code == "COMMUNITY_WORKSPACE_STATE_BUSY"


def test_bootstrap_restart_preserves_ids_versions_and_counts(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    first_runtime = _runtime(repository)
    first = first_runtime.bootstrap()
    assert first is not None

    second_runtime = _runtime(repository)
    second = second_runtime.bootstrap()
    assert second is not None

    assert second.workspace.workspace_id == first.workspace.workspace_id
    assert second.workspace.version == first.workspace.version
    assert [item.agent_instance_id for item in second.agent_instances] == [
        item.agent_instance_id for item in first.agent_instances
    ]
    assert [item.version for item in second.agent_instances] == [
        item.version for item in first.agent_instances
    ]
    quota = repository.get_quota()
    assert quota is not None
    assert (quota.workspace_count, quota.enabled_agent_count) == (1, 3)


def test_concurrent_bootstrap_has_one_aggregate(tmp_path: Path) -> None:
    repository = _repository(tmp_path)

    def invoke(_: int):
        runtime = _runtime(repository)
        result = runtime.bootstrap()
        assert result is not None
        return (
            result.workspace.workspace_id,
            tuple(item.agent_instance_id for item in result.agent_instances),
        )

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(invoke, range(20)))

    assert len(set(results)) == 1
    assert len(repository.list_workspaces()) == 1
    workspace_id = results[0][0]
    assert len(repository.list_agent_instances(workspace_id)) == 3


def test_rename_and_disable_survive_restart_without_false_red(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    runtime = _runtime(repository)
    first = runtime.bootstrap()
    assert first is not None
    actor = ActorContext(
        tenant_id=COMMUNITY_BOOTSTRAP_TENANT_ID,
        subject_id="admin-a",
    )

    renamed = runtime.service_required().update_workspace(
        actor=actor,
        idempotency_key="rename-once",
        workspace_id=first.workspace.workspace_id,
        name="Renamed Workspace",
        expected_version=first.workspace.version,
    )
    crm = runtime.lookup_profile_instance(actor, profile_key="crm")
    disabled = runtime.service_required().disable_agent(
        actor=actor,
        idempotency_key="disable-crm-once",
        agent_instance_id=crm.agent_instance_id,
        expected_version=crm.version,
        disabled_reason="user choice",
    )

    restarted = _runtime(repository)
    restarted.bootstrap()

    assert renamed.name == "Renamed Workspace"
    assert disabled.status.value == "disabled"
    assert restarted.service_required().get_default_workspace(actor=actor).name == (
        "Renamed Workspace"
    )
    assert restarted.readiness()["ok"] is True
    assert restarted.readiness()["agents"]["enabled"] == 2


def test_runtime_resolver_is_actor_scoped_and_requires_enabled(
    tmp_path: Path,
) -> None:
    runtime = _runtime(_repository(tmp_path))
    runtime.bootstrap()
    actor = ActorContext(
        tenant_id=COMMUNITY_BOOTSTRAP_TENANT_ID,
        subject_id="user-a",
    )

    crm = runtime.require_enabled_agent(
        actor,
        project_id="crm",
        profile_key="crm",
    )
    assert crm.profile_key == "crm"

    with pytest.raises(WorkspaceControlError) as conflict:
        runtime.require_enabled_agent(
            actor,
            project_id="erp",
            profile_key="crm",
        )
    assert conflict.value.code == "COMMUNITY_AGENT_SELECTOR_CONFLICT"

    with pytest.raises(WorkspaceControlError) as not_allowed:
        runtime.require_enabled_agent(actor, project_id="biao")
    assert not_allowed.value.code == "COMMUNITY_AGENT_PROFILE_NOT_ALLOWED"

    with pytest.raises(WorkspaceControlError) as cross_tenant:
        runtime.list_profile_instances(
            ActorContext(tenant_id="tenant-b", subject_id="user-b")
        )
    assert cross_tenant.value.code == "WORKSPACE_NOT_FOUND"


def test_runtime_resolves_and_revalidates_trusted_binding(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    runtime = _runtime(repository)
    result = runtime.bootstrap()
    assert result is not None
    actor = ActorContext(
        tenant_id=COMMUNITY_BOOTSTRAP_TENANT_ID,
        subject_id="user-a",
    )

    binding = runtime.resolve_enabled_binding(
        actor,
        project_id="crm",
        profile_key="crm",
    )
    quota = repository.get_quota()
    assert quota is not None
    crm = next(item for item in result.agent_instances if item.profile_key == "crm")
    assert binding.model_dump() == {
        "installation_scope_id": quota.installation_scope_id,
        "tenant_id": result.workspace.tenant_id,
        "workspace_id": result.workspace.workspace_id,
        "project_id": crm.project_id,
        "profile_key": crm.profile_key,
        "agent_instance_id": crm.agent_instance_id,
    }
    assert _bound_context(binding).require_workspace_binding().binding_proof is binding

    restored = runtime.revalidate_persisted_binding(**binding.model_dump())

    assert restored is not binding
    assert restored.model_dump() == binding.model_dump()
    assert (
        _bound_context(restored).require_workspace_binding().binding_proof is restored
    )
    assert (
        runtime.require_enabled_agent(
            actor,
            project_id="crm",
            profile_key="crm",
        ).agent_instance_id
        == binding.agent_instance_id
    )


def test_runtime_binding_rejects_selector_conflict_before_state_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = _runtime(_repository(tmp_path))
    runtime.bootstrap()
    actor = ActorContext(
        tenant_id=COMMUNITY_BOOTSTRAP_TENANT_ID,
        subject_id="user-a",
    )

    def state_read_must_not_run(*args, **kwargs):
        raise AssertionError("selector conflict reached persistent state")

    monkeypatch.setattr(runtime, "_validated_state", state_read_must_not_run)
    with pytest.raises(WorkspaceControlError) as caught:
        runtime.resolve_enabled_binding(
            actor,
            project_id="erp",
            profile_key="crm",
        )
    assert caught.value.code == "COMMUNITY_AGENT_SELECTOR_CONFLICT"


def test_runtime_binding_rejects_cross_tenant_before_selector_or_repository(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = _repository(tmp_path)
    runtime = _runtime(repository)
    runtime.bootstrap()

    def repository_read_must_not_run(*args, **kwargs):
        raise AssertionError("cross-tenant actor reached repository state")

    for method_name in (
        "get_quota",
        "get_workspace",
        "list_workspaces",
        "list_agent_instances",
    ):
        monkeypatch.setattr(
            repository,
            method_name,
            repository_read_must_not_run,
        )

    with pytest.raises(WorkspaceControlError) as caught:
        runtime.resolve_enabled_binding(
            ActorContext(tenant_id="another-tenant", subject_id="user-b"),
            project_id="biao",
            profile_key="biao",
        )

    assert caught.value.code == "WORKSPACE_NOT_FOUND"


def test_disabled_agent_is_rejected_before_runtime_use(tmp_path: Path) -> None:
    runtime = _runtime(_repository(tmp_path))
    runtime.bootstrap()
    actor = ActorContext(
        tenant_id=COMMUNITY_BOOTSTRAP_TENANT_ID,
        subject_id="admin-a",
    )
    binding = runtime.resolve_enabled_binding(
        actor,
        project_id="crm",
        profile_key="crm",
    )
    crm = runtime.lookup_profile_instance(actor, profile_key="crm")
    runtime.service_required().disable_agent(
        actor=actor,
        idempotency_key="disable-before-run",
        agent_instance_id=crm.agent_instance_id,
        expected_version=crm.version,
    )

    with pytest.raises(WorkspaceControlError) as caught:
        runtime.require_enabled_agent(
            actor,
            project_id="crm",
            profile_key="crm",
        )
    assert caught.value.code == "COMMUNITY_AGENT_INSTANCE_DISABLED"

    with pytest.raises(WorkspaceControlError) as restored:
        runtime.revalidate_persisted_binding(**binding.model_dump())
    assert restored.value.code == "COMMUNITY_AGENT_INSTANCE_DISABLED"


@pytest.mark.parametrize(
    "field_name",
    (
        "installation_scope_id",
        "tenant_id",
        "workspace_id",
        "project_id",
        "profile_key",
        "agent_instance_id",
    ),
)
def test_persisted_binding_revalidation_rejects_each_locator_mismatch(
    tmp_path: Path,
    field_name: str,
) -> None:
    runtime = _runtime(_repository(tmp_path))
    runtime.bootstrap()
    actor = ActorContext(
        tenant_id=COMMUNITY_BOOTSTRAP_TENANT_ID,
        subject_id="user-a",
    )
    binding = runtime.resolve_enabled_binding(
        actor,
        project_id="crm",
        profile_key="crm",
    )
    locator = binding.model_dump()
    locator[field_name] = f"{locator[field_name]}-tampered"

    with pytest.raises(WorkspaceControlError) as caught:
        runtime.revalidate_persisted_binding(**locator)

    assert caught.value.code == "WORKSPACE_BINDING_LOCATOR_MISMATCH"
    assert binding.workspace_id not in caught.value.message
    assert binding.agent_instance_id not in caught.value.message


def test_cross_tenant_binding_locator_is_rejected_before_state_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = _repository(tmp_path)
    runtime = _runtime(repository)
    runtime.bootstrap()
    actor = ActorContext(
        tenant_id=COMMUNITY_BOOTSTRAP_TENANT_ID,
        subject_id="user-a",
    )
    locator = runtime.resolve_enabled_binding(
        actor,
        project_id="crm",
        profile_key="crm",
    ).model_dump()
    locator["tenant_id"] = "another-tenant"

    def repository_read_must_not_run(*args, **kwargs):
        raise AssertionError("cross-tenant locator reached repository state")

    for method_name in (
        "get_quota",
        "get_workspace",
        "list_workspaces",
        "list_agent_instances",
    ):
        monkeypatch.setattr(
            repository,
            method_name,
            repository_read_must_not_run,
        )
    with pytest.raises(WorkspaceControlError) as caught:
        runtime.revalidate_persisted_binding(**locator)

    assert caught.value.code == "WORKSPACE_BINDING_LOCATOR_MISMATCH"


@pytest.mark.parametrize(
    "field_name",
    (
        "installation_scope_id",
        "tenant_id",
        "workspace_id",
        "project_id",
        "profile_key",
        "agent_instance_id",
    ),
)
@pytest.mark.parametrize("invalid_kind", ("blank", "control"))
def test_malformed_binding_locator_is_rejected_before_state_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    field_name: str,
    invalid_kind: str,
) -> None:
    repository = _repository(tmp_path)
    runtime = _runtime(repository)
    runtime.bootstrap()
    actor = ActorContext(
        tenant_id=COMMUNITY_BOOTSTRAP_TENANT_ID,
        subject_id="user-a",
    )
    locator = runtime.resolve_enabled_binding(
        actor,
        project_id="crm",
        profile_key="crm",
    ).model_dump()
    locator[field_name] = " " if invalid_kind == "blank" else f"{locator[field_name]}\n"

    def repository_read_must_not_run(*args, **kwargs):
        raise AssertionError("malformed locator reached repository state")

    for method_name in (
        "get_quota",
        "get_workspace",
        "list_workspaces",
        "list_agent_instances",
    ):
        monkeypatch.setattr(
            repository,
            method_name,
            repository_read_must_not_run,
        )
    with pytest.raises(WorkspaceControlError) as caught:
        runtime.revalidate_persisted_binding(**locator)

    assert caught.value.code == "WORKSPACE_BINDING_LOCATOR_MISMATCH"


def test_plain_json_binding_is_untrusted_until_runtime_revalidation(
    tmp_path: Path,
) -> None:
    runtime = _runtime(_repository(tmp_path))
    runtime.bootstrap()
    actor = ActorContext(
        tenant_id=COMMUNITY_BOOTSTRAP_TENANT_ID,
        subject_id="user-a",
    )
    trusted = runtime.resolve_enabled_binding(
        actor,
        project_id="crm",
        profile_key="crm",
    )

    untrusted = WorkspaceRunBinding.model_validate_json(trusted.model_dump_json())

    with pytest.raises(WorkspaceBindingError) as caught:
        _bound_context(untrusted).require_workspace_binding()
    assert caught.value.code == "WORKSPACE_BINDING_UNTRUSTED"

    revalidated = runtime.revalidate_persisted_binding(**untrusted.model_dump())
    assert (
        _bound_context(revalidated).require_workspace_binding().binding_proof
        is revalidated
    )


def test_catalog_drift_fails_readiness_without_leaking_state(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    runtime = _runtime(repository)
    runtime.bootstrap()
    connection = sqlite3.connect(repository.db_path)
    try:
        connection.execute(
            """
            UPDATE control_agent_instances
            SET project_id = 'biao'
            WHERE profile_key = 'mall'
            """
        )
        connection.commit()
    finally:
        connection.close()

    status = runtime.readiness()

    assert status["ok"] is False
    assert status["reason_code"] == "COMMUNITY_WORKSPACE_INTEGRITY_FAILED"
    assert COMMUNITY_BOOTSTRAP_TENANT_ID not in str(status)


@pytest.mark.parametrize(
    ("column", "value"),
    (
        ("status", "archived"),
        ("slug", "tampered-community-workspace"),
    ),
)
def test_workspace_identity_drift_fails_readiness(
    tmp_path: Path,
    column: str,
    value: str,
) -> None:
    repository = _repository(tmp_path)
    runtime = _runtime(repository)
    runtime.bootstrap()
    assert column in {"slug", "status"}
    connection = sqlite3.connect(repository.db_path)
    try:
        connection.execute(
            f"UPDATE control_workspaces SET {column} = ? WHERE is_default = 1",
            (value,),
        )
        connection.commit()
    finally:
        connection.close()

    status = runtime.readiness()

    assert status["ok"] is False
    assert status["reason_code"] == "COMMUNITY_WORKSPACE_INTEGRITY_FAILED"
    assert COMMUNITY_BOOTSTRAP_TENANT_ID not in str(status)


def test_fixed_bootstrap_idempotency_key_is_stable() -> None:
    assert COMMUNITY_BOOTSTRAP_IDEMPOTENCY_KEY == "community-bootstrap-default-v1"
