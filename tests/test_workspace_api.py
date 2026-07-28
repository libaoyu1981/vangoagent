from __future__ import annotations

import asyncio
from pathlib import Path
import sqlite3
from typing import Any

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
import pytest

from app.gateway.workspace_api import (
    create_workspace_router,
    workspace_error_response,
)
from app.persistence.workspace_sqlite_repo import (
    SQLiteWorkspaceControlRepository,
)
from app.workspaces.bootstrap import (
    COMMUNITY_BOOTSTRAP_TENANT_ID,
    build_community_workspace_runtime,
)
from app.workspaces.contracts import WorkspaceControlError
from vango_harness.context import (
    Identity,
    RunContext,
    TenantContext,
    WorkspaceBindingError,
    _trusted_workspace_run_binding,
)


@pytest.fixture
def api(tmp_path: Path):
    repository = SQLiteWorkspaceControlRepository(tmp_path / "workspace-control.db")
    runtime = build_community_workspace_runtime(
        repository=repository,
        config={"yudao": {"auth_mode": "mock"}},
        edition="community",
        runtime_profile_projects={"crm": "crm", "erp": "erp", "mall": "mall"},
        runtime_enabled_profile_keys=("crm", "erp", "mall"),
    )
    runtime.bootstrap()
    identities = {
        "admin": Identity(
            user_id="admin-a",
            roles=["admin"],
            permissions=["*"],
            attrs={"tenant_id": COMMUNITY_BOOTSTRAP_TENANT_ID},
        ),
        "user": Identity(
            user_id="user-a",
            roles=["common"],
            permissions=[],
            attrs={"tenant_id": COMMUNITY_BOOTSTRAP_TENANT_ID},
        ),
        "manager": Identity(
            user_id="manager-a",
            roles=["common"],
            permissions=[
                "workspace:current:manage",
                "agent:official:toggle",
            ],
            attrs={"tenant_id": COMMUNITY_BOOTSTRAP_TENANT_ID},
        ),
        "other": Identity(
            user_id="admin-b",
            roles=["admin"],
            permissions=["*"],
            attrs={"tenant_id": "tenant-b"},
        ),
    }

    async def resolve_identity(request: Request) -> Identity | None:
        authorization = request.headers.get("authorization", "")
        if not authorization.startswith("Bearer "):
            return None
        return identities.get(authorization.removeprefix("Bearer "))

    def resolve_tenant(identity: Identity) -> TenantContext:
        return TenantContext(
            tenant_id=str(identity.attrs.get("tenant_id") or ""),
            source="identity",
        )

    app = FastAPI()
    app.include_router(
        create_workspace_router(
            runtime=runtime,
            resolve_identity=resolve_identity,
            resolve_tenant=resolve_tenant,
        )
    )

    @app.get("/disabled-problem")
    async def disabled_problem(request: Request):
        return workspace_error_response(
            request,
            WorkspaceControlError(
                "COMMUNITY_AGENT_INSTANCE_DISABLED",
                "secret internal disabled reason",
            ),
            operation="agent.run",
            capability="agent.run.interactive",
        )

    return {
        "client": TestClient(app),
        "runtime": runtime,
        "repository": repository,
    }


def _auth(name: str = "admin") -> dict[str, str]:
    return {"Authorization": f"Bearer {name}"}


def _trusted_gateway_context() -> RunContext:
    binding = _trusted_workspace_run_binding(
        installation_scope_id="ins_gateway_test",
        tenant_id="101",
        workspace_id="wsp_gateway_test",
        project_id="crm",
        profile_key="crm",
        agent_instance_id="agi_gateway_test",
    )
    return RunContext(
        run_id="run-gateway-test",
        thread_id="thread-gateway-test",
        identity=Identity(user_id="gateway-test-user"),
        tenant_id=binding.tenant_id,
        tenant=TenantContext(tenant_id=binding.tenant_id, source="test"),
        project=binding.project_id,
        workspace_binding=binding,
        state={"profile_key": "crm", "agent_profile": "crm"},
    )


class _DuplicateScopeProbe:
    def __init__(self) -> None:
        self.calls = 0

    def _called(self):
        self.calls += 1
        raise AssertionError("duplicate scope proxy method was called")

    def __eq__(self, other: object) -> bool:
        del other
        return self._called()

    def __ne__(self, other: object) -> bool:
        del other
        return self._called()

    def __bool__(self) -> bool:
        return self._called()

    def __str__(self) -> str:
        return self._called()

    def __repr__(self) -> str:
        return self._called()


def _current(api: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    response = api["client"].get("/v1/workspaces", headers=_auth())
    assert response.status_code == 200
    workspace = response.json()["data"][0]
    return workspace, workspace["agents"]


def test_session_call_preserves_matching_binding_proof_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.gateway import main

    ctx = _trusted_gateway_context()
    proof = ctx.workspace_binding

    class Runtime:
        enabled = False

    class Sessions:
        def fetch(self, **kwargs: object) -> dict[str, object]:
            return kwargs

    monkeypatch.setattr(main, "_COMMUNITY_WORKSPACE_RUNTIME", Runtime())
    monkeypatch.setattr(main, "_SESSIONS", Sessions())

    result = asyncio.run(
        main._session_call(
            ctx,
            "fetch",
            workspace_binding=proof,
            tenant_id="101",
        )
    )

    assert result["workspace_binding"] is proof
    assert result["tenant_id"] == "101"


@pytest.mark.parametrize("runtime_enabled", (False, True))
@pytest.mark.parametrize(
    "mutation",
    (
        "proof_only",
        "proof_and_projections",
        "same_trusted_replacement",
        "different_trusted_replacement",
    ),
)
def test_session_call_rejects_binding_downgrade_before_repository_lookup(
    monkeypatch: pytest.MonkeyPatch,
    runtime_enabled: bool,
    mutation: str,
) -> None:
    from app.gateway import main

    ctx = _trusted_gateway_context()

    class Runtime:
        enabled = runtime_enabled

    class Sessions:
        def __init__(self) -> None:
            self.lookup_count = 0
            self.call_count = 0

        def __getattribute__(self, name: str):
            if name == "fetch":
                lookup_count = object.__getattribute__(self, "lookup_count")
                object.__setattr__(self, "lookup_count", lookup_count + 1)
            return object.__getattribute__(self, name)

        def fetch(self, **kwargs: object) -> dict[str, object]:
            self.call_count += 1
            return kwargs

    sessions = Sessions()
    monkeypatch.setattr(main, "_COMMUNITY_WORKSPACE_RUNTIME", Runtime())
    monkeypatch.setattr(main, "_SESSIONS", sessions)

    first = asyncio.run(
        main._session_call(
            ctx,
            "fetch",
            tenant_id="101",
        )
    )
    assert first["tenant_id"] == "101"
    assert sessions.lookup_count == 1
    assert sessions.call_count == 1

    if mutation in {"proof_only", "proof_and_projections"}:
        object.__setattr__(ctx, "workspace_binding", None)
        if mutation == "proof_and_projections":
            for field_name in (
                "installation_scope_id",
                "workspace_id",
                "profile_key",
                "agent_instance_id",
            ):
                object.__setattr__(ctx, field_name, "")
    else:
        workspace_id = (
            "wsp_gateway_test"
            if mutation == "same_trusted_replacement"
            else "wsp_gateway_replacement"
        )
        replacement = _trusted_workspace_run_binding(
            installation_scope_id="ins_gateway_test",
            tenant_id="101",
            workspace_id=workspace_id,
            project_id="crm",
            profile_key="crm",
            agent_instance_id="agi_gateway_test",
        )
        object.__setattr__(ctx, "workspace_binding", replacement)
        object.__setattr__(ctx, "workspace_id", workspace_id)

    with pytest.raises(WorkspaceBindingError) as caught:
        asyncio.run(
            main._session_call(
                ctx,
                "fetch",
                tenant_id="101",
            )
        )

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"
    assert sessions.lookup_count == 1
    assert sessions.call_count == 1


@pytest.mark.parametrize(
    ("runtime_enabled", "should_succeed"),
    ((False, True), (True, False)),
)
def test_session_call_unbound_truth_table_is_build_runtime_driven(
    monkeypatch: pytest.MonkeyPatch,
    runtime_enabled: bool,
    should_succeed: bool,
) -> None:
    from app.gateway import main

    ctx = RunContext(
        run_id="run-enterprise-legacy",
        thread_id="thread-enterprise-legacy",
        identity=Identity(user_id="legacy-user"),
        tenant_id="202",
        tenant=TenantContext(tenant_id="202", source="authenticated"),
        project="crm",
    )

    class Runtime:
        enabled = runtime_enabled

    class Sessions:
        def __init__(self) -> None:
            self.lookup_count = 0
            self.call_count = 0

        def __getattribute__(self, name: str):
            if name == "fetch":
                lookup_count = object.__getattribute__(self, "lookup_count")
                object.__setattr__(self, "lookup_count", lookup_count + 1)
            return object.__getattribute__(self, name)

        def fetch(self, **kwargs: object) -> dict[str, object]:
            self.call_count += 1
            return kwargs

    sessions = Sessions()
    monkeypatch.setattr(main, "_COMMUNITY_WORKSPACE_RUNTIME", Runtime())
    monkeypatch.setattr(main, "_SESSIONS", sessions)

    if should_succeed:
        result = asyncio.run(
            main._session_call(
                ctx,
                "fetch",
                tenant_id="202",
            )
        )
        assert result["tenant_id"] == "202"
        assert sessions.lookup_count == 1
        assert sessions.call_count == 1
    else:
        with pytest.raises(WorkspaceBindingError) as caught:
            asyncio.run(
                main._session_call(
                    ctx,
                    "fetch",
                    tenant_id="202",
                )
            )
        assert caught.value.code == "WORKSPACE_BINDING_REQUIRED"
        assert sessions.lookup_count == 0
        assert sessions.call_count == 0


def test_session_call_rejects_scope_proxy_without_magic_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.gateway import main

    ctx = _trusted_gateway_context()
    probe = _DuplicateScopeProbe()

    class Runtime:
        enabled = False

    class SessionsMustNotRun:
        def __getattr__(self, name: str):
            raise AssertionError(f"scope proxy reached Session lookup: {name}")

    monkeypatch.setattr(main, "_COMMUNITY_WORKSPACE_RUNTIME", Runtime())
    monkeypatch.setattr(main, "_SESSIONS", SessionsMustNotRun())

    with pytest.raises(WorkspaceBindingError) as caught:
        asyncio.run(
            main._session_call(
                ctx,
                "fetch",
                tenant_id=probe,
            )
        )

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"
    assert probe.calls == 0


@pytest.mark.parametrize(
    ("method", "path", "kwargs"),
    [
        ("get", "/v1/workspaces", {}),
        ("post", "/v1/workspaces", {"json": {"slug": "x", "name": "X"}}),
        ("get", "/v1/workspaces/unknown", {}),
        ("patch", "/v1/workspaces/unknown", {"json": {"name": "X"}}),
        ("delete", "/v1/workspaces/unknown", {}),
        ("get", "/v1/workspaces/unknown/agents", {}),
        ("post", "/v1/workspaces/unknown/agents/crm:enable", {}),
        ("post", "/v1/workspaces/unknown/agents/crm:disable", {}),
    ],
)
def test_all_workspace_endpoints_require_authentication(
    api: dict[str, Any],
    method: str,
    path: str,
    kwargs: dict[str, Any],
) -> None:
    response = getattr(api["client"], method)(path, **kwargs)

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["code"] == "AUTHENTICATION_REQUIRED"


def test_list_returns_exact_safe_community_aggregate(api: dict[str, Any]) -> None:
    response = api["client"].get(
        "/v1/workspaces",
        headers={**_auth("user"), "X-Request-ID": "safe-request-1"},
    )

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert len(body["data"]) == 1
    workspace = body["data"][0]
    assert workspace["slug"] == "community-default"
    assert {item["profile_key"] for item in workspace["agents"]} == {
        "crm",
        "erp",
        "mall",
    }
    assert {item["project_id"] for item in workspace["agents"]} == {
        "crm",
        "erp",
        "mall",
    }
    assert body["meta"] == {
        "edition": "community",
        "workspace": {"current": 1, "limit": 1},
        "enabled_agents": {"current": 3, "limit": 3},
        "allowed_profile_keys": ["crm", "erp", "mall"],
    }
    forbidden = {
        "installation_scope_id",
        "owner_subject_id",
        "created_by",
        "updated_by",
        "tenant_id",
    }
    assert forbidden.isdisjoint(workspace)
    assert all(forbidden.isdisjoint(item) for item in workspace["agents"])


def test_single_workspace_embeds_agents_meta_and_strong_etag(
    api: dict[str, Any],
) -> None:
    workspace, agents = _current(api)

    response = api["client"].get(
        f"/v1/workspaces/{workspace['workspace_id']}",
        headers=_auth("user"),
    )

    assert response.status_code == 200
    assert response.headers["etag"] == f'"v{workspace["version"]}"'
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["data"]["agents"] == agents
    assert response.json()["meta"]["workspace"] == {"current": 1, "limit": 1}


def test_read_is_allowed_but_mutation_needs_role_or_permission(
    api: dict[str, Any],
) -> None:
    workspace, _ = _current(api)
    forbidden = api["client"].patch(
        f"/v1/workspaces/{workspace['workspace_id']}",
        headers={
            **_auth("user"),
            "Idempotency-Key": "rename-user",
            "If-Match": f'"v{workspace["version"]}"',
        },
        json={"name": "Forbidden"},
    )
    allowed = api["client"].patch(
        f"/v1/workspaces/{workspace['workspace_id']}",
        headers={
            **_auth("manager"),
            "Idempotency-Key": "rename-manager",
            "If-Match": f'"v{workspace["version"]}"',
        },
        json={"name": "Manager Workspace"},
    )

    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == "WORKSPACE_MUTATION_FORBIDDEN"
    assert allowed.status_code == 200
    assert allowed.json()["data"]["name"] == "Manager Workspace"


def test_second_workspace_is_stably_rejected_without_count_change(
    api: dict[str, Any],
) -> None:
    before = api["repository"].get_quota()
    response = api["client"].post(
        "/v1/workspaces",
        headers={**_auth(), "Idempotency-Key": "second-workspace"},
        json={"slug": "second", "name": "Second"},
    )
    after = api["repository"].get_quota()

    assert response.status_code == 403
    assert response.json()["code"] == "COMMUNITY_WORKSPACE_LIMIT_EXCEEDED"
    assert response.json()["detail"] == "社区源码版仅支持 1 个工作空间。"
    assert response.headers["cache-control"] == "no-store"
    assert before is not None and after is not None
    assert (after.workspace_count, after.enabled_agent_count) == (
        before.workspace_count,
        before.enabled_agent_count,
    )


def test_scope_fields_are_rejected_and_identity_tenant_is_authoritative(
    api: dict[str, Any],
) -> None:
    response = api["client"].post(
        "/v1/workspaces",
        headers={**_auth(), "Idempotency-Key": "scope-injection"},
        json={
            "slug": "second",
            "name": "Second",
            "tenant_id": "tenant-b",
        },
    )

    assert response.status_code == 422
    assert response.json()["code"] == "UNTRUSTED_SCOPE_INPUT"


def test_workspace_request_body_is_bounded(api: dict[str, Any]) -> None:
    response = api["client"].post(
        "/v1/workspaces",
        headers={**_auth(), "Idempotency-Key": "oversized-body"},
        json={"slug": "second", "name": "x" * (17 * 1024)},
    )

    assert response.status_code == 413
    assert response.json()["code"] == "REQUEST_BODY_TOO_LARGE"


def test_cross_tenant_and_unknown_are_indistinguishable(api: dict[str, Any]) -> None:
    workspace, _ = _current(api)
    cross = api["client"].get(
        f"/v1/workspaces/{workspace['workspace_id']}",
        headers=_auth("other"),
    )
    missing = api["client"].get(
        "/v1/workspaces/wsp_missing",
        headers=_auth(),
    )

    assert cross.status_code == missing.status_code == 404
    assert cross.json()["code"] == missing.json()["code"] == "WORKSPACE_NOT_FOUND"
    assert workspace["workspace_id"] not in str(cross.json())


def test_cross_tenant_mutations_stop_before_operation_persistence(
    api: dict[str, Any],
) -> None:
    workspace, agents = _current(api)
    crm = next(item for item in agents if item["profile_key"] == "crm")

    def operation_count() -> int:
        connection = sqlite3.connect(api["repository"].db_path)
        try:
            return int(
                connection.execute(
                    "SELECT COUNT(*) FROM control_workspace_operations"
                ).fetchone()[0]
            )
        finally:
            connection.close()

    before = operation_count()
    responses = (
        api["client"].post(
            "/v1/workspaces",
            headers={**_auth("other"), "Idempotency-Key": "other-create"},
            json={"slug": "other", "name": "Other"},
        ),
        api["client"].patch(
            f"/v1/workspaces/{workspace['workspace_id']}",
            headers={
                **_auth("other"),
                "Idempotency-Key": "other-rename",
                "If-Match": f'"v{workspace["version"]}"',
            },
            json={"name": "Other"},
        ),
        api["client"].post(
            (f"/v1/workspaces/{workspace['workspace_id']}/agents/crm:disable"),
            headers={
                **_auth("other"),
                "Idempotency-Key": "other-disable",
                "If-Match": f'"v{crm["version"]}"',
            },
        ),
    )

    assert all(response.status_code == 404 for response in responses)
    assert all(
        response.json()["code"] == "WORKSPACE_NOT_FOUND" for response in responses
    )
    assert operation_count() == before


def test_default_delete_is_fixed_403_and_calls_no_mutation(
    api: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace, _ = _current(api)
    calls: list[str] = []
    service = api["runtime"].service_required()

    def forbidden_mutation(*args, **kwargs):
        del args, kwargs
        calls.append("mutation")
        raise AssertionError("DELETE must not call a repository mutation")

    monkeypatch.setattr(service, "create_workspace", forbidden_mutation)
    monkeypatch.setattr(service, "update_workspace", forbidden_mutation)
    monkeypatch.setattr(service, "enable_agent", forbidden_mutation)
    monkeypatch.setattr(service, "disable_agent", forbidden_mutation)

    response = api["client"].delete(
        f"/v1/workspaces/{workspace['workspace_id']}",
        headers=_auth(),
    )

    assert response.status_code == 403
    assert response.json()["code"] == ("COMMUNITY_DEFAULT_WORKSPACE_DELETE_FORBIDDEN")
    assert calls == []


@pytest.mark.parametrize(
    "if_match",
    [
        None,
        'W/"v1"',
        "*",
        '"v1","v2"',
        "v1",
        '"v0"',
        '"v01"',
        '"v-1"',
        f'"v{"9" * 5_000}"',
        '"v9223372036854775808"',
    ],
)
def test_rename_requires_one_canonical_strong_if_match(
    api: dict[str, Any],
    if_match: str | None,
) -> None:
    workspace, _ = _current(api)
    headers = {
        **_auth(),
        "Idempotency-Key": "invalid-if-match",
    }
    if if_match is not None:
        headers["If-Match"] = if_match

    response = api["client"].patch(
        f"/v1/workspaces/{workspace['workspace_id']}",
        headers=headers,
        json={"name": "No Change"},
    )

    expected_status = 428 if if_match is None else 422
    expected_code = "PRECONDITION_REQUIRED" if if_match is None else "IF_MATCH_INVALID"
    assert response.status_code == expected_status
    assert response.json()["code"] == expected_code


def test_rename_etag_replay_reuse_and_stale_version(api: dict[str, Any]) -> None:
    workspace, _ = _current(api)
    path = f"/v1/workspaces/{workspace['workspace_id']}"
    headers = {
        **_auth(),
        "Idempotency-Key": "rename-idempotent",
        "If-Match": f'"v{workspace["version"]}"',
    }

    first = api["client"].patch(
        path,
        headers=headers,
        json={"name": "Renamed Once"},
    )
    replay = api["client"].patch(
        path,
        headers=headers,
        json={"name": "Renamed Once"},
    )
    reused = api["client"].patch(
        path,
        headers=headers,
        json={"name": "Different Name"},
    )
    stale = api["client"].patch(
        path,
        headers={
            **_auth(),
            "Idempotency-Key": "rename-stale",
            "If-Match": f'"v{workspace["version"]}"',
        },
        json={"name": "Stale"},
    )

    assert first.status_code == replay.status_code == 200
    assert first.json() == replay.json()
    assert first.headers["etag"] == replay.headers["etag"] == '"v2"'
    assert reused.status_code == 409
    assert reused.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert stale.status_code == 412
    assert stale.json()["code"] == "WORKSPACE_VERSION_CONFLICT"


def test_mutations_require_idempotency_key(api: dict[str, Any]) -> None:
    workspace, agents = _current(api)
    crm = next(item for item in agents if item["profile_key"] == "crm")

    create = api["client"].post(
        "/v1/workspaces",
        headers=_auth(),
        json={"slug": "second", "name": "Second"},
    )
    rename = api["client"].patch(
        f"/v1/workspaces/{workspace['workspace_id']}",
        headers={**_auth(), "If-Match": f'"v{workspace["version"]}"'},
        json={"name": "No Key"},
    )
    disable = api["client"].post(
        f"/v1/workspaces/{workspace['workspace_id']}/agents/crm:disable",
        headers={**_auth(), "If-Match": f'"v{crm["version"]}"'},
    )

    assert create.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    assert rename.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    assert disable.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    assert {create.status_code, rename.status_code, disable.status_code} == {422}


def test_agent_disable_replay_then_enable_updates_persistent_meta(
    api: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace, agents = _current(api)
    crm = next(item for item in agents if item["profile_key"] == "crm")
    path = f"/v1/workspaces/{workspace['workspace_id']}/agents/crm:disable"
    headers = {
        **_auth(),
        "Idempotency-Key": "disable-crm-api",
        "If-Match": f'"v{crm["version"]}"',
    }

    first = api["client"].post(path, headers=headers)
    monkeypatch.setattr(
        api["runtime"],
        "lookup_profile_instance",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("disable replay performed a repository pre-read")
        ),
    )
    replay = api["client"].post(path, headers=headers)
    enabled = api["client"].post(
        path.removesuffix(":disable") + ":enable",
        headers={
            **_auth(),
            "Idempotency-Key": "enable-crm-api",
            "If-Match": first.headers["etag"],
        },
    )
    final = api["client"].get("/v1/workspaces", headers=_auth("user"))

    assert first.status_code == replay.status_code == 200
    assert first.json() == replay.json()
    assert first.json()["data"]["enabled"] is False
    assert first.headers["etag"] == '"v2"'
    assert enabled.status_code == 200
    assert enabled.json()["data"]["enabled"] is True
    assert enabled.headers["etag"] == '"v3"'
    assert final.json()["meta"]["enabled_agents"] == {"current": 3, "limit": 3}


@pytest.mark.parametrize("disabled_reason", [" ", "x" * 257])
def test_disable_reason_validation_is_422(
    api: dict[str, Any],
    disabled_reason: str,
) -> None:
    workspace, agents = _current(api)
    crm = next(item for item in agents if item["profile_key"] == "crm")
    response = api["client"].post(
        f"/v1/workspaces/{workspace['workspace_id']}/agents/crm:disable",
        headers={
            **_auth(),
            "Idempotency-Key": f"invalid-reason-{len(disabled_reason)}",
            "If-Match": f'"v{crm["version"]}"',
        },
        json={"disabled_reason": disabled_reason},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "DISABLED_REASON_INVALID"


def test_biao_and_unknown_profiles_are_rejected(api: dict[str, Any]) -> None:
    workspace, _ = _current(api)
    for profile in ("biao", "unknown"):
        response = api["client"].post(
            (f"/v1/workspaces/{workspace['workspace_id']}/agents/{profile}:enable"),
            headers={
                **_auth(),
                "Idempotency-Key": f"enable-{profile}",
                "If-Match": '"v1"',
            },
        )
        assert response.status_code == 403
        assert response.json()["code"] == "COMMUNITY_AGENT_PROFILE_NOT_ALLOWED"


def test_agent_if_match_stale_is_412(api: dict[str, Any]) -> None:
    workspace, agents = _current(api)
    crm = next(item for item in agents if item["profile_key"] == "crm")
    disable_path = f"/v1/workspaces/{workspace['workspace_id']}/agents/crm:disable"
    first = api["client"].post(
        disable_path,
        headers={
            **_auth(),
            "Idempotency-Key": "disable-before-stale",
            "If-Match": f'"v{crm["version"]}"',
        },
    )
    stale = api["client"].post(
        disable_path.removesuffix(":disable") + ":enable",
        headers={
            **_auth(),
            "Idempotency-Key": "enable-stale",
            "If-Match": f'"v{crm["version"]}"',
        },
    )

    assert first.status_code == 200
    assert stale.status_code == 412
    assert stale.json()["code"] == "AGENT_VERSION_CONFLICT"


def test_problem_details_are_safe_and_request_id_is_bounded(
    api: dict[str, Any],
) -> None:
    response = api["client"].post(
        "/v1/workspaces",
        headers={
            **_auth(),
            "Idempotency-Key": "safe-problem",
            "X-Request-ID": "token=secret value with spaces",
        },
        json={"slug": "second", "name": "Second"},
    )
    body = response.json()

    assert response.headers["content-type"].startswith("application/problem+json")
    assert set(body) == {
        "type",
        "title",
        "status",
        "code",
        "detail",
        "operation",
        "capability",
        "request_id",
        "retryable",
    }
    assert body["request_id"] != "token=secret value with spaces"
    assert "secret" not in str(body)
    assert "sqlite" not in str(body).lower()
    assert str(api["repository"].db_path) not in str(body)


def test_public_error_adapter_maps_disabled_agent_problem(
    api: dict[str, Any],
) -> None:
    response = api["client"].get(
        "/disabled-problem",
        headers={"X-Request-ID": "chat-safe-1"},
    )

    assert response.status_code == 409
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "COMMUNITY_AGENT_INSTANCE_DISABLED"
    assert response.json()["operation"] == "agent.run"
    assert response.json()["capability"] == "agent.run.interactive"
    assert response.json()["request_id"] == "chat-safe-1"
    assert response.json()["detail"] == ("该 Agent 当前已禁用，请先在工作空间中启用。")
    assert "secret internal disabled reason" not in str(response.json())
