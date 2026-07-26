"""P01 Stage 0a fail-closed regression checks.

These are intentionally isolated: they never enter application lifespan or
call a real IdP, provider, database, backup, or automation executor.
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

import app.gateway.main as main
from app.gateway.control_plane_safety import ScopeResolutionError, resolve_project_scope
from app.persistence.run_event_repo import RunEventRepository
from app.projects.base import ProjectRegistry
from app.rag.knowledge_registry import KnowledgeRegistryStore
from vango_harness.context import Identity, RunContext, TenantContext


class _Project:
    def __init__(self, key: str):
        self.key = key


def _identity(user_id: str = "user-a", *, roles: list[str] | None = None) -> Identity:
    return Identity(
        user_id=user_id,
        channel_user_id=user_id,
        roles=roles or [],
        permissions=["*"] if roles else ["agent:biao:notice:search"],
        attrs={"tenant_id": "tenant-a", "tenant_source": "test", "data_scope": "ALL"},
    )


def _patch_identity(monkeypatch, ident: Identity) -> None:
    async def fake_identity(request, fallback_user="demo-user"):
        return ident

    monkeypatch.setattr(main, "_identity", fake_identity)


def test_scope_resolution_never_treats_explicit_unknown_as_default():
    registry = ProjectRegistry(default_key="safe")
    registry.register(_Project("safe"))
    registry.register(_Project("other"))

    assert resolve_project_scope(
        registry,
        requested_project=None,
        requested_profile=None,
        profile_lookup=lambda _: None,
    ).project.key == "safe"

    with pytest.raises(ScopeResolutionError, match="unknown_project"):
        resolve_project_scope(
            registry,
            requested_project="missing",
            requested_profile=None,
            profile_lookup=lambda _: None,
        )

    with pytest.raises(ScopeResolutionError, match="unknown_profile"):
        resolve_project_scope(
            registry,
            requested_project=None,
            requested_profile="missing-profile",
            profile_lookup=lambda _: None,
        )


def test_registry_hides_denied_tenant_existence_and_provider_metadata(tmp_path):
    store = KnowledgeRegistryStore.from_config(
        {
            "rag": {
                "registry": {"state_file": str(tmp_path / "registry.json")},
                "knowledge": {
                    "private-kb": {
                        "enabled": True,
                        "provider": "ragflow",
                        "project": "biao",
                        "profiles": ["biao"],
                        "dataset_ids": ["provider-private-dataset"],
                        "document_ids": ["provider-private-document"],
                        "tenant_ids": ["tenant-a"],
                        "data_scopes": ["ALL"],
                        "lifecycle_status": "draft",
                    }
                },
            }
        }
    )
    denied = store.list_status(
        identity=Identity(
            user_id="tenant-b-user",
            permissions=["agent:biao:notice:search"],
            attrs={"tenant_id": "tenant-b", "data_scope": "ALL"},
        ),
        tenant=TenantContext(tenant_id="tenant-b", source="test"),
        project="biao",
        profile_key="biao",
        include_private=True,
    )

    assert denied["data"] == []
    assert "provider-private" not in json.dumps(denied)


def test_run_events_are_authorized_bounded_and_redacted(monkeypatch, tmp_path):
    repo = RunEventRepository(str(tmp_path / "events.db"))
    ident = _identity()
    _patch_identity(monkeypatch, ident)
    monkeypatch.setattr(main, "_RUN_EVENTS", repo)
    ctx = RunContext(
        run_id="run-sensitive",
        thread_id="thread-sensitive",
        tenant_id="tenant-a",
        identity=ident,
        project="biao",
    )
    repo.append(
        ctx,
        "tool_call_requested",
        {
            "prompt": "李四 13800138000",
            "nested": {"unicode": "秘密内容", "token": "sk-real-secret"},
            "tool_name": "notice_search",
        },
    )

    response = TestClient(main.app).get("/v1/runs/run-sensitive/events")

    assert response.status_code == 200
    body = response.json()
    assert body["window"]["window_limit"] == 500
    assert body["window"]["returned"] == 1
    assert body["window"]["truncated"] is False
    assert body["window"]["window_order"] == "seq_asc"
    rendered = json.dumps(body, ensure_ascii=False)
    assert "13800138000" not in rendered
    assert "秘密内容" not in rendered
    assert "sk-real-secret" not in rendered
    assert body["data"][0]["content_included"] is False


def test_file_center_unknown_profile_and_global_kill_are_fail_closed(monkeypatch):
    _patch_identity(monkeypatch, _identity("admin-a", roles=["admin"]))
    client = TestClient(main.app)

    unknown_profile = client.get("/v1/files", params={"profile_key": "does-not-exist"})
    global_kill = client.post(
        "/v1/admin/automation/kill-switch",
        json={"enabled": True, "reason": "test"},
    )

    assert unknown_profile.status_code == 400
    assert unknown_profile.json()["detail"] == "unknown_profile"
    assert global_kill.status_code == 501
    assert global_kill.json()["disposition"] == "fail_closed"


def test_automation_allowlist_cannot_expand_caller_scope():
    canonical = main._automation_allowlist("tenant-a", "biao", "biao")
    assert canonical == {
        "tenant_ids": ["tenant-a"],
        "projects": ["biao"],
        "profile_keys": ["biao"],
    }
    with pytest.raises(ValueError, match="outside_caller_scope"):
        main._automation_allowlist(
            "tenant-a",
            "biao",
            "biao",
            {"tenant_ids": ["tenant-b"], "projects": ["biao"], "profile_keys": ["biao"]},
        )
    with pytest.raises(ValueError, match="profile_scope_required"):
        main._automation_allowlist("tenant-a", "biao", None)


def test_approval_public_dto_never_reflects_draft_result_or_error():
    row = {
        "approval_id": "approval-safe",
        "status": "failed",
        "tool_name": "mcp__biao__write_plan",
        "project": "biao",
        "idempotency_key": "idempotency-user@example.test",
        "draft": {
            "args": {"path": "C:/private/secret.txt", "token": "sk-never-export"},
            "preview": {"requester": "\u674e\u56db", "token": "sk-preview-secret", "count": 1},
        },
        "result": {"content": "\u4e0d\u5e94\u51fa\u73b0\u7684\u7ed3\u679c"},
        "error": "Bearer approval-secret",
        "run_id": "run-private",
        "thread_id": "thread-private",
        "user_id": "user-private",
        "decision_reason": "reason-private",
    }

    public = main._approval_response(row)
    admin = main._approval_admin_response(row)
    public_rendered = json.dumps(public, ensure_ascii=False)
    admin_rendered = json.dumps(admin, ensure_ascii=False)

    for secret in ("C:/private/secret.txt", "sk-never-export", "sk-preview-secret", "\u4e0d\u5e94\u51fa\u73b0\u7684\u7ed3\u679c", "approval-secret"):
        assert secret not in public_rendered
        assert secret not in admin_rendered
    # The non-admin DTO stays narrowed: correlation keys are admin-only.
    assert "run-private" not in public_rendered
    assert "thread-private" not in public_rendered
    # The admin DTO restores run_id/thread_id as RunTrace correlation keys \u2026
    assert admin["run_id"] == "run-private"
    assert admin["thread_id"] == "thread-private"
    # \u2026 while the other narrowed fields stay removed.
    assert "user_id" not in admin
    assert "decision_reason" not in admin
    assert "reason-private" not in admin_rendered
    assert public["preview"]["token"] == "<redacted>"
    assert public["maker_user_id"] == "user-private"
    assert public["outcome"]["result_recorded"] is False
    assert public["outcome"]["error_recorded"] is True
    assert public["outcome"]["receipt_recorded"] is False
