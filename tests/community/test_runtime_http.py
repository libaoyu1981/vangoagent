from __future__ import annotations

import os
import secrets

import pytest


os.environ.setdefault("VANGO_COMMUNITY_BOOTSTRAP_TOKEN", secrets.token_urlsafe(48))

from app.edition import EDITION_NAME  # noqa: E402


if EDITION_NAME != "community":
    pytest.skip(
        "community runtime smoke executes in an exported Community candidate",
        allow_module_level=True,
    )


from fastapi.testclient import TestClient  # noqa: E402

import app.gateway.main as main  # noqa: E402
from app.persistence.memory_repo import MemoryRepository  # noqa: E402
from app.persistence.run_event_repo import RunEventRepository  # noqa: E402
from app.persistence.session_repo import SessionRepository  # noqa: E402
from app.workspaces.contracts import ActorContext  # noqa: E402
from vango_harness.context import Identity, RunContext, TenantContext  # noqa: E402
from vango_harness.messages import Event  # noqa: E402


_TOKEN = os.environ["VANGO_COMMUNITY_BOOTSTRAP_TOKEN"]
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}
_CRM_HEADERS = {
    **_AUTH,
    "X-Vango-Project": "crm",
    "X-Vango-Agent-Profile": "crm",
}


def test_exported_community_runtime_auth_status_chat_and_sessions(monkeypatch, tmp_path):
    class Loop:
        async def run(self, ctx, messages):
            assert ctx.state["workspace_state_authority"] is not None
            assert messages
            yield Event(type="final", data={"content": "community runtime smoke"})

    sessions = SessionRepository(
        str(tmp_path / "community-sessions.db"),
        require_workspace_binding=True,
    )
    memories = MemoryRepository(
        str(tmp_path / "community-memories.db"),
        require_workspace_binding=True,
    )
    events = RunEventRepository(
        str(tmp_path / "community-events.db"),
        require_workspace_binding=True,
    )

    class Embeddings:
        async def embed(self, values):
            return [[0.0] for _ in values]

    monkeypatch.setattr(main, "_SESSIONS", sessions)
    monkeypatch.setattr(main, "_MEMORY", memories)
    monkeypatch.setattr(main, "_RUN_EVENTS", events)
    monkeypatch.setattr(main, "_EMB", Embeddings())
    monkeypatch.setattr(main, "build_loop", lambda *args: Loop())
    monkeypatch.setattr(
        main,
        "_runtime_knowledge_ids_for_profile",
        lambda *args, **kwargs: [],
    )

    with TestClient(main.app) as client:
        assert client.get("/ready").status_code == 200
        assert client.get("/docs").status_code == 200
        canonical = client.get("/v1/license/status")
        compatibility = client.get("/v1/edition/status")
        assert canonical.status_code == compatibility.status_code == 200
        assert canonical.json()["edition"] == "community"

        assert client.get("/v1/conversations?profile_key=crm").status_code == 401
        assert client.get(
            "/v1/conversations?profile_key=crm", headers=_CRM_HEADERS
        ).status_code == 200
        assert client.get(
            "/v1/conversations?profile_key=crm",
            headers={"Authorization": "Bearer not-the-bootstrap-token"},
        ).status_code == 401
        removed_profile = client.get(
            "/v1/conversations?profile_key=biao",
            headers=_AUTH,
        )
        assert removed_profile.status_code == 400
        assert removed_profile.json() == {
            "detail": "unknown_profile",
            "scope": "unsupported",
        }

        scope_spoof = client.post(
            "/v1/chat",
            headers={**_CRM_HEADERS, "X-Workspace-Id": "client-supplied-scope"},
            json={
                "message": "scope spoof must fail",
                "profile_key": "crm",
                "thread_id": "scope-spoof",
            },
        )
        assert scope_spoof.status_code == 422
        assert scope_spoof.json()["code"] == "WORKSPACE_BINDING_ARGUMENT_FORBIDDEN"

        chat = client.post(
            "/v1/chat",
            headers=_CRM_HEADERS,
            json={
                "message": "community runtime smoke",
                "profile_key": "crm",
                "thread_id": "community-runtime-smoke",
            },
        )
        assert chat.status_code == 200
        assert "event: final" in chat.text

        messages = client.get(
            "/v1/conversations/community-runtime-smoke/messages",
            headers=_AUTH,
        )
        assert messages.status_code == 200
        assert [item["role"] for item in messages.json()["data"]] == [
            "user",
            "assistant",
        ]

        updated = client.patch(
            "/v1/conversations/community-runtime-smoke",
            headers=_AUTH,
            json={"title": "community authority verified", "pinned": True},
        )
        assert updated.status_code == 200
        searched = client.get(
            "/v1/conversations/search",
            headers=_CRM_HEADERS,
            params={"q": "community runtime smoke", "profile_key": "crm"},
        )
        assert searched.status_code == 200
        search_payload = searched.json()
        assert search_payload["summary"]["total"] == 2
        assert {
            item["conversation_id"] for item in search_payload["data"]
        } == {"community-runtime-smoke"}
        assert {item["role"] for item in search_payload["data"]} == {
            "user",
            "assistant",
        }

        feedback = client.post(
            "/v1/conversations/community-runtime-smoke/feedback",
            headers=_AUTH,
            json={
                "message_ts": "community-runtime-message",
                "rating": "up",
                "categories": ["authority"],
            },
        )
        assert feedback.status_code == 200
        listed_feedback = client.get(
            "/v1/conversations/community-runtime-smoke/feedback",
            headers=_AUTH,
        )
        assert listed_feedback.status_code == 200
        assert listed_feedback.json()["data"][0]["rating"] == "up"

        identity = Identity(user_id="community-bootstrap-admin")
        authority = main._COMMUNITY_WORKSPACE_RUNTIME.resolve_enabled_authority(
            ActorContext(
                tenant_id="community-local",
                subject_id=identity.user_id,
            ),
            project_id="crm",
            profile_key="crm",
        )
        conversation = sessions.get_conversation(
            "community-runtime-smoke",
            tenant_id="community-local",
            authority=authority,
        )
        assert conversation is not None
        assert conversation["user_id"] == identity.user_id
        events.append(
            RunContext(
                run_id="community-runtime-run",
                request_id="community-runtime-request",
                trace_id="community-runtime-trace",
                thread_id="community-runtime-smoke",
                tenant_id="community-local",
                tenant=TenantContext(tenant_id="community-local", source="test"),
                identity=identity,
                project="crm",
                workspace_binding=authority.binding,
                state={"workspace_state_authority": authority},
            ),
            "run_started",
            {"source": "community runtime smoke"},
        )

        conversation_events = client.get(
            "/v1/conversations/community-runtime-smoke/events",
            headers=_AUTH,
        )
        assert conversation_events.status_code == 200
        assert any(
            item["event_type"] == "run_started"
            for item in conversation_events.json()["data"]
        )
        run_events = client.get(
            "/v1/runs/community-runtime-run/events",
            headers=_AUTH,
        )
        assert run_events.status_code == 200
        assert [item["event_type"] for item in run_events.json()["data"]] == [
            "run_started"
        ]

        conversation_evidence = client.get(
            "/v1/conversations/community-runtime-smoke/evidence",
            headers=_AUTH,
        )
        assert conversation_evidence.status_code == 200
        assert conversation_evidence.json()["data"]["audit_anchor"]["audit_intent"] == (
            "run_evidence_exported"
        )
        run_evidence = client.get(
            "/v1/runs/community-runtime-run/evidence",
            headers=_AUTH,
        )
        assert run_evidence.status_code == 200
        assert run_evidence.json()["data"]["audit_anchor"]["audit_intent"] == (
            "run_evidence_exported"
        )

        memory = client.post(
            "/v1/memories",
            headers=_CRM_HEADERS,
            json={"name": "community-memory", "content": "strict authority memory"},
        )
        assert memory.status_code == 200
        listed_memory = client.get(
            "/v1/memories?profile_key=crm",
            headers=_CRM_HEADERS,
        )
        assert listed_memory.status_code == 200
        assert [item["name"] for item in listed_memory.json()["data"]] == [
            "community-memory"
        ]
        deleted_memory = client.delete(
            f"/v1/memories/{listed_memory.json()['data'][0]['id']}",
            headers=_AUTH,
        )
        assert deleted_memory.status_code == 200

        cleared = client.delete(
            "/v1/conversations/community-runtime-smoke/messages",
            headers=_AUTH,
        )
        assert cleared.status_code == 200
        assert cleared.json()["data"]["cleared"] == 2
        assert client.get(
            "/v1/conversations/community-runtime-smoke/messages",
            headers=_AUTH,
        ).json()["data"] == []
        deleted = client.delete(
            "/v1/conversations/community-runtime-smoke",
            headers=_AUTH,
        )
        assert deleted.status_code == 200
        assert all(
            row["id"] != "community-runtime-smoke"
            for row in client.get(
                "/v1/conversations?profile_key=crm", headers=_CRM_HEADERS
            ).json()["data"]
        )
