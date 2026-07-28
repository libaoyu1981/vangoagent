from __future__ import annotations

import asyncio
from dataclasses import replace

from fastapi.testclient import TestClient
import pytest

import app.gateway.main as main
from app.workspaces.contracts import (
    AgentInstanceRecord,
    AgentInstanceStatus,
    WorkspaceControlError,
)
from vango_harness.context import (
    Identity,
    RunContext,
    TenantContext,
    WorkspaceBindingError,
    WorkspaceRunBinding,
    _trusted_workspace_run_binding,
)
from vango_harness.messages import Event


def _identity() -> Identity:
    return Identity(
        user_id="community-user",
        channel_user_id="community-user",
        roles=["admin"],
        permissions=["*"],
        attrs={
            "tenant_id": "community-local",
            "tenant_source": "test",
        },
    )


def _trusted_context() -> RunContext:
    binding = _trusted_workspace_run_binding(
        installation_scope_id="ins_test",
        tenant_id="community-local",
        workspace_id="wsp_test",
        project_id="crm",
        profile_key="crm",
        agent_instance_id="agi_crm",
    )
    return RunContext(
        run_id="run-trusted",
        thread_id="thread-trusted",
        identity=_identity(),
        tenant_id=binding.tenant_id,
        tenant=TenantContext(tenant_id=binding.tenant_id, source="test"),
        project=binding.project_id,
        workspace_binding=binding,
    )


def _instance(
    profile_key: str,
    *,
    status: AgentInstanceStatus,
    version: int,
) -> AgentInstanceRecord:
    return AgentInstanceRecord(
        agent_instance_id=f"agi_{profile_key}",
        installation_scope_id="ins_test",
        tenant_id="community-local",
        workspace_id="wsp_test",
        project_id=profile_key,
        profile_key=profile_key,
        status=status,
        quota_consuming=status is AgentInstanceStatus.ENABLED,
        config_revision_id=None,
        disabled_reason="disabled for test"
        if status is AgentInstanceStatus.DISABLED
        else None,
        version=version,
        created_by="bootstrap",
        created_at="2026-07-27T00:00:00+00:00",
        updated_by="community-user",
        updated_at="2026-07-27T00:00:00+00:00",
    )


def _patch_identity(monkeypatch) -> None:
    async def resolve(request, fallback_user="demo-user"):
        del request, fallback_user
        return _identity()

    monkeypatch.setattr(main, "_identity", resolve)


def test_disabled_agent_stops_before_any_session_write_or_model_call(
    monkeypatch,
) -> None:
    class DeniedRuntime:
        enabled = True

        def resolve_enabled_binding(self, actor, *, project_id, profile_key=None):
            assert actor.tenant_id == "community-local"
            assert project_id == "crm"
            assert profile_key == "crm"
            raise WorkspaceControlError(
                "COMMUNITY_AGENT_INSTANCE_DISABLED",
                "the requested Community Agent is disabled",
            )

    class SessionsMustNotRun:
        def __getattr__(self, name):
            raise AssertionError(f"session side effect ran before Agent gate: {name}")

    _patch_identity(monkeypatch)
    monkeypatch.setattr(main, "_COMMUNITY_WORKSPACE_RUNTIME", DeniedRuntime())
    monkeypatch.setattr(main, "_SESSIONS", SessionsMustNotRun())
    monkeypatch.setattr(
        main,
        "build_loop",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("model loop was built before Agent gate")
        ),
    )

    response = TestClient(main.app).post(
        "/v1/chat",
        headers={
            "X-Vango-Project": "crm",
            "X-Vango-Agent-Profile": "crm",
            "X-Request-Id": "request-disabled-agent",
        },
        json={"message": "must stop before all side effects", "profile_key": "crm"},
    )

    assert response.status_code == 409
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json() == {
        "type": (
            "https://docs.vangoagent.example/problems/community-agent-instance-disabled"
        ),
        "title": "Community Agent Instance Disabled",
        "status": 409,
        "code": "COMMUNITY_AGENT_INSTANCE_DISABLED",
        "detail": "该 Agent 当前已禁用，请先在工作空间中启用。",
        "operation": "agent.run.interactive",
        "capability": "agent.run.interactive",
        "request_id": "request-disabled-agent",
        "retryable": False,
    }


def test_conflicting_profile_selectors_stop_before_agent_and_session_side_effects(
    monkeypatch,
) -> None:
    class Runtime:
        enabled = True

        def resolve_enabled_binding(self, *args, **kwargs):
            del args, kwargs
            raise AssertionError("conflicting selectors reached the Agent gate")

    class SessionsMustNotRun:
        def __getattr__(self, name):
            raise AssertionError(f"session side effect ran after conflict: {name}")

    _patch_identity(monkeypatch)
    monkeypatch.setattr(main, "_COMMUNITY_WORKSPACE_RUNTIME", Runtime())
    monkeypatch.setattr(main, "_SESSIONS", SessionsMustNotRun())

    response = TestClient(main.app).post(
        "/v1/chat",
        headers={
            "X-Vango-Project": "crm",
            "X-Vango-Agent-Profile": "erp",
            "X-Request-Id": "request-selector-conflict",
        },
        json={"message": "must stop", "profile_key": "crm"},
    )

    assert response.status_code == 409
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "COMMUNITY_AGENT_SELECTOR_CONFLICT"
    assert response.json()["request_id"] == "request-selector-conflict"


@pytest.mark.parametrize(
    "header_name",
    (
        "X-Tenant-Id",
        "X-Vango-Tenant",
        "X-Workspace-Id",
        "X-Agent-Instance-Id",
        "X-Installation-Scope-Id",
    ),
)
def test_client_scope_headers_are_rejected_before_identity_or_side_effects(
    monkeypatch,
    header_name: str,
) -> None:
    class Runtime:
        enabled = True

    async def identity_must_not_run(*args, **kwargs):
        del args, kwargs
        raise AssertionError("scope header reached identity resolution")

    class SessionsMustNotRun:
        def __getattr__(self, name):
            raise AssertionError(f"scope header reached Session: {name}")

    monkeypatch.setattr(main, "_COMMUNITY_WORKSPACE_RUNTIME", Runtime())
    monkeypatch.setattr(main, "_identity", identity_must_not_run)
    monkeypatch.setattr(main, "_SESSIONS", SessionsMustNotRun())

    response = TestClient(main.app).post(
        "/v1/chat",
        headers={
            header_name: "attacker-selected-scope",
            "X-Request-Id": "request-forged-scope-header",
        },
        json={"message": "must stop before authority access"},
    )

    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "WORKSPACE_BINDING_ARGUMENT_FORBIDDEN"
    assert "attacker-selected-scope" not in response.text


@pytest.mark.parametrize(
    ("field_name", "field_value"),
    (
        ("tenant_id", "tenant-forged"),
        ("workspace_id", "workspace-forged"),
        ("agent_instance_id", "agent-forged"),
        ("installation_scope_id", "installation-forged"),
        ("project_id", "project-forged"),
        ("workspace_binding", {"workspace_id": "workspace-forged"}),
    ),
)
def test_client_scope_body_fields_are_rejected_before_endpoint_side_effects(
    monkeypatch,
    field_name: str,
    field_value: object,
) -> None:
    class Runtime:
        enabled = True

    async def identity_must_not_run(*args, **kwargs):
        del args, kwargs
        raise AssertionError("extra scope body reached identity resolution")

    class SessionsMustNotRun:
        def __getattr__(self, name):
            raise AssertionError(f"extra scope body reached Session: {name}")

    monkeypatch.setattr(main, "_COMMUNITY_WORKSPACE_RUNTIME", Runtime())
    monkeypatch.setattr(main, "_identity", identity_must_not_run)
    monkeypatch.setattr(main, "_SESSIONS", SessionsMustNotRun())

    response = TestClient(main.app).post(
        "/v1/chat",
        json={
            "message": "must stop in request validation",
            field_name: field_value,
        },
    )

    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "WORKSPACE_BINDING_ARGUMENT_FORBIDDEN"
    assert str(field_value) not in response.text


def test_chat_builds_trusted_context_before_every_session_access(
    monkeypatch,
) -> None:
    binding = _trusted_workspace_run_binding(
        installation_scope_id="ins_test",
        tenant_id="community-local",
        workspace_id="wsp_test",
        project_id="crm",
        profile_key="crm",
        agent_instance_id="agi_crm",
    )
    events: list[str] = []
    session_contexts: list[RunContext] = []
    loop_contexts: list[RunContext] = []

    class Runtime:
        enabled = True

        def resolve_enabled_binding(self, actor, *, project_id, profile_key=None):
            assert actor.tenant_id == binding.tenant_id
            assert project_id == binding.project_id
            assert profile_key == binding.profile_key
            events.append("resolve_binding")
            return binding

    async def session_call(ctx, operation, *args, **kwargs):
        del args, kwargs
        ctx.require_workspace_binding()
        session_contexts.append(ctx)
        events.append(f"session:{operation}")
        if operation == "get_conversation":
            return None
        if operation == "list_messages":
            return [{"role": "user", "content": "hello"}]
        return None

    class Loop:
        async def run(self, ctx, messages):
            assert messages
            ctx.require_workspace_binding()
            loop_contexts.append(ctx)
            events.append("model")
            yield Event(type="final", data={"content": "done"})

    def build_loop(project, profile):
        assert project.key == "crm"
        assert profile.key == "crm"
        events.append("build_loop")
        return Loop()

    _patch_identity(monkeypatch)
    monkeypatch.setattr(main, "_COMMUNITY_WORKSPACE_RUNTIME", Runtime())
    monkeypatch.setattr(main, "_session_call", session_call)
    monkeypatch.setattr(main, "build_loop", build_loop)
    monkeypatch.setattr(
        main,
        "_runtime_knowledge_ids_for_profile",
        lambda *args, **kwargs: [],
    )

    response = TestClient(main.app).post(
        "/v1/chat",
        headers={
            "X-Vango-Project": "crm",
            "X-Vango-Agent-Profile": "crm",
            "X-Request-Id": "request-trusted-binding",
        },
        json={"message": "hello", "profile_key": "crm"},
    )

    assert response.status_code == 200
    assert "event: final" in response.text
    assert events.index("resolve_binding") < events.index("session:get_conversation")
    assert events.index("session:list_messages") < events.index("build_loop")
    assert events.index("build_loop") < events.index("model")
    assert session_contexts
    assert loop_contexts == [session_contexts[0]]
    ctx = session_contexts[0]
    assert all(item is ctx for item in session_contexts)
    assert ctx.workspace_binding is binding
    assert ctx.installation_scope_id == binding.installation_scope_id
    assert ctx.workspace_id == binding.workspace_id
    assert ctx.profile_key == binding.profile_key
    assert ctx.agent_instance_id == binding.agent_instance_id
    assert ctx.state["profile_key"] == binding.profile_key
    assert ctx.state["agent_profile"] == binding.profile_key
    assert "workspace_id" not in ctx.state
    assert "agent_instance_id" not in ctx.state
    assert binding.workspace_id not in response.text
    assert binding.agent_instance_id not in response.text


def test_session_transition_gate_rejects_untrusted_binding_before_repo_lookup(
    monkeypatch,
) -> None:
    binding = WorkspaceRunBinding(
        installation_scope_id="ins_test",
        tenant_id="community-local",
        workspace_id="wsp_test",
        project_id="crm",
        profile_key="crm",
        agent_instance_id="agi_crm",
    )
    ctx = RunContext(
        run_id="run-untrusted",
        thread_id="thread-untrusted",
        identity=_identity(),
        tenant_id="community-local",
        tenant=TenantContext(tenant_id="community-local", source="test"),
        project="crm",
        workspace_binding=binding,
    )

    class Runtime:
        enabled = True

    class SessionsMustNotRun:
        def __getattr__(self, name):
            raise AssertionError(f"untrusted binding reached Session: {name}")

    monkeypatch.setattr(main, "_COMMUNITY_WORKSPACE_RUNTIME", Runtime())
    monkeypatch.setattr(main, "_SESSIONS", SessionsMustNotRun())

    with pytest.raises(WorkspaceBindingError) as caught:
        asyncio.run(
            main._session_call(
                ctx,
                "get_conversation",
                "thread-untrusted",
                tenant_id="community-local",
            )
        )

    assert caught.value.code == "WORKSPACE_BINDING_UNTRUSTED"


def test_session_transition_gate_injects_tenant_from_trusted_binding(
    monkeypatch,
) -> None:
    ctx = _trusted_context()
    calls: list[dict[str, object]] = []

    class Runtime:
        enabled = False

    class Sessions:
        def fetch(self, *args, **kwargs):
            del args
            calls.append(kwargs)
            return kwargs

    monkeypatch.setattr(main, "_COMMUNITY_WORKSPACE_RUNTIME", Runtime())
    monkeypatch.setattr(main, "_SESSIONS", Sessions())

    injected = asyncio.run(main._session_call(ctx, "fetch", "thread-trusted"))
    matching = asyncio.run(
        main._session_call(
            ctx,
            "fetch",
            "thread-trusted",
            tenant_id="community-local",
            workspace_id="wsp_test",
            project_id="crm",
        )
    )

    assert injected["tenant_id"] == ctx.workspace_binding.tenant_id
    assert matching["tenant_id"] == ctx.workspace_binding.tenant_id
    assert matching["workspace_id"] == ctx.workspace_binding.workspace_id
    assert matching["project_id"] == ctx.workspace_binding.project_id
    assert calls == [injected, matching]


@pytest.mark.parametrize(
    ("scope_key", "conflicting_value"),
    (
        ("tenant_id", "tenant-other"),
        ("installation_scope_id", "ins_other"),
        ("workspace_id", "wsp_other"),
        ("project_id", "erp"),
        ("profile_key", "erp"),
        ("agent_instance_id", "agi_other"),
        ("workspace_binding", None),
    ),
)
def test_session_transition_gate_rejects_conflicting_scope_before_repo_lookup(
    monkeypatch,
    scope_key: str,
    conflicting_value: object,
) -> None:
    ctx = _trusted_context()

    class Runtime:
        enabled = False

    class SessionsMustNotBeInspected:
        def __getattr__(self, name):
            raise AssertionError(f"conflicting scope reached Session lookup: {name}")

    monkeypatch.setattr(main, "_COMMUNITY_WORKSPACE_RUNTIME", Runtime())
    monkeypatch.setattr(main, "_SESSIONS", SessionsMustNotBeInspected())

    with pytest.raises(WorkspaceBindingError) as caught:
        asyncio.run(
            main._session_call(
                ctx,
                "fetch",
                "thread-trusted",
                **{scope_key: conflicting_value},
            )
        )

    assert caught.value.code == "WORKSPACE_BINDING_MISMATCH"
    assert str(conflicting_value) not in caught.value.message


def test_unbound_enterprise_session_transition_preserves_legacy_tenant_argument(
    monkeypatch,
) -> None:
    ctx = RunContext(
        run_id="run-enterprise",
        thread_id="thread-enterprise",
        identity=Identity(user_id="enterprise-user"),
        tenant_id="tenant-enterprise",
        project="enterprise-project",
    )

    class Runtime:
        enabled = False

    class Sessions:
        def fetch(self, *args, **kwargs):
            del args
            return kwargs

    monkeypatch.setattr(main, "_COMMUNITY_WORKSPACE_RUNTIME", Runtime())
    monkeypatch.setattr(main, "_SESSIONS", Sessions())

    result = asyncio.run(
        main._session_call(
            ctx,
            "fetch",
            "thread-enterprise",
            tenant_id="tenant-enterprise",
        )
    )

    assert result == {"tenant_id": "tenant-enterprise"}


def test_workspace_binding_metrics_text_exposes_only_fixed_labels(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        main,
        "workspace_binding_metrics_snapshot",
        lambda: (
            {
                ("session_gate", "mismatch"): 2,
                ("tool_gate", "argument_forbidden"): 3,
            },
            {"scope": 4, "profile": 1},
        ),
    )

    text = main._workspace_binding_metrics_text()

    assert (
        'vango_workspace_binding_rejection_total'
        '{stage="session_gate",reason="mismatch"} 2'
    ) in text
    assert (
        'vango_workspace_binding_rejection_total'
        '{stage="tool_gate",reason="argument_forbidden"} 3'
    ) in text
    assert (
        'vango_workspace_binding_state_shadow_total{key_class="scope"} 4'
    ) in text
    assert "community-local" not in text
    assert "wsp_test" not in text
    assert "agi_crm" not in text


def test_user_profile_catalog_uses_persistent_instance_status(
    monkeypatch,
) -> None:
    instances = (
        _instance("crm", status=AgentInstanceStatus.ENABLED, version=1),
        _instance("erp", status=AgentInstanceStatus.DISABLED, version=2),
        _instance("mall", status=AgentInstanceStatus.ENABLED, version=3),
    )

    class Runtime:
        enabled = True

        def list_profile_instances(self, actor):
            assert actor.tenant_id == "community-local"
            return instances

    _patch_identity(monkeypatch)
    monkeypatch.setattr(main, "_COMMUNITY_WORKSPACE_RUNTIME", Runtime())
    monkeypatch.setattr(main, "_allowed_tool_names", lambda *args, **kwargs: [])
    monkeypatch.setitem(
        main._AGENT_PROFILES,
        "crm",
        replace(main._AGENT_PROFILES["crm"], enabled=False),
    )

    response = TestClient(main.app).get("/v1/agent/profiles")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    rows = {row["key"]: row for row in response.json()["data"]}
    assert set(rows) == {"crm", "erp", "mall"}
    assert rows["crm"]["agent_instance_id"] == "agi_crm"
    assert rows["crm"]["workspace_id"] == "wsp_test"
    assert rows["crm"]["status"] == "enabled"
    assert rows["crm"]["version"] == 1
    assert rows["crm"]["enabled"] is True
    assert rows["crm"]["available_tool_names"] == []
    assert rows["crm"]["available"] is True
    assert rows["erp"]["status"] == "disabled"
    assert rows["erp"]["version"] == 2
    assert rows["erp"]["available"] is False
