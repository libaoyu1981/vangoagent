from __future__ import annotations

import asyncio
import json
import sqlite3
from typing import Any

from fastapi.testclient import TestClient

import app.gateway.main as main
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.sqlite_repo import SqliteRepository
from app.rag.knowledge_registry import KnowledgeRegistryStore
from app.rag.middleware import RagRetrievalMiddleware
from app.rag.provider import RAG_EVIDENCE_STATE_KEY, RAG_TRACE_STATE_KEY, RagProviderRegistry, RagRetrieveRequest, RagRetrieveResult
from app.rag.provider import RagChunk
from app.rag.rollout import RagRolloutPolicy, RagRolloutStore
from vango_harness.context import Identity, RunContext, TenantContext
from vango_harness.messages import Message, Role
from vango_harness.models.base import ModelRequest
from vango_harness.run_events import SINK_STATE_KEY


class _Sink:
    def __init__(self):
        self.events: list[tuple[str, dict[str, Any]]] = []

    def append(self, ctx, event_type: str, payload: dict[str, Any]):
        self.events.append((event_type, payload))
        return {"seq": len(self.events)}


class _Provider:
    name = "ragflow"

    def __init__(self):
        self.calls = 0

    async def retrieve(self, request: RagRetrieveRequest, ctx: RunContext) -> RagRetrieveResult:
        self.calls += 1
        return RagRetrieveResult(
            provider=self.name,
            chunks=(
                RagChunk(
                    provider=self.name,
                    knowledge_id="kb",
                    document_id="doc-1",
                    chunk_id="chunk-1",
                    content="trusted registry evidence",
                    score=0.9,
                    metadata={
                        "tenant_id": ctx.tenant_id,
                        "project": "biao",
                        "knowledge_id": "kb",
                        "profile_key": "biao",
                        "acl_scope": "tenant",
                        "source_id": "src-1",
                        "doc_version": "v1",
                        "sensitivity": "internal",
                        "data_scope_version": "v1",
                    },
                ),
            ),
            candidate_count=1,
            filtered_count=1,
            metadata_filter=request.metadata_filter,
            metrics={"mock": True},
        )

    async def health(self):
        return {"status": "ok"}

    def status(self):
        return {"name": self.name, "enabled": True, "state": "ready"}


def _config(tmp_path):
    return {
        "rag": {
            "registry": {"state_file": str(tmp_path / "knowledge-registry.json")},
            "knowledge": {
                "kb": {
                    "enabled": True,
                    "provider": "ragflow",
                    "project": "biao",
                    "profiles": ["biao"],
                    "dataset_ids": ["dataset-1"],
                    "tenant_ids": ["tenant-a"],
                    "data_scopes": ["ALL"],
                    "sensitivity": "internal",
                    "owner": "platform",
                    "lifecycle_status": "ready_for_gray",
                    "eval_status": "passed",
                    "rollout_status": "ready_for_gray",
                    "embedding_model": "embed",
                    "embedding_dim": 384,
                    "metadata_schema": {
                        "required": [
                            "tenant_id",
                            "project",
                            "knowledge_id",
                            "profile_key",
                            "acl_scope",
                            "source_id",
                            "doc_version",
                            "sensitivity",
                            "data_scope_version",
                        ]
                    },
                    "metadata_quality": {
                        "invalid_value_count": 0,
                        "stale_doc_version_count": 0,
                        "sensitivity_missing_count": 0,
                        "source_id_duplicate_count": 0,
                    },
                }
            },
        }
    }


def _enabled_rollout(tmp_path):
    store = RagRolloutStore(tmp_path / "rollout.json")
    request = store.create_request(
        {
            "tenant_ids": ["tenant-a"],
            "projects": ["biao"],
            "profile_keys": ["biao"],
            "knowledge_ids": ["kb"],
        },
        actor="admin-a",
    )
    store.approve(request["request_id"], actor="admin-a")
    store.enable(request["request_id"], actor="admin-a")
    return RagRolloutPolicy(store)


def _ctx(data_scope="ALL"):
    ctx = RunContext(
        run_id="run-registry",
        thread_id="thread-registry",
        tenant_id="tenant-a",
        identity=Identity(user_id="user-a", permissions=["agent:biao:notice:search"], attrs={"tenant_id": "tenant-a", "data_scope": data_scope, "data_scope_version": "v1"}),
        project="biao",
    )
    ctx.state["agent_profile"] = "biao"
    ctx.state["knowledge_ids"] = ["kb"]
    ctx.state["current_message"] = "find registry evidence"
    ctx.state[SINK_STATE_KEY] = _Sink()
    return ctx


def test_registry_bootstrap_exposes_runtime_mapping_and_profile_filter(tmp_path):
    store = KnowledgeRegistryStore.from_config(_config(tmp_path))
    ident = Identity(user_id="u", permissions=["agent:biao:notice:search"], attrs={"tenant_id": "tenant-a", "data_scope": "ALL"})
    tenant = TenantContext(tenant_id="tenant-a", source="test")

    status = store.list_status(
        identity=ident,
        tenant=tenant,
        project="biao",
        profile_key="biao",
    )
    mapping = store.runtime_mappings()[0]

    assert status["summary"]["runtime_enabled"] == 1
    assert status["data"][0]["metadata_quality"]["metadata_schema_complete"] is True
    assert status["data"][0]["authorization"]["allowed"] is True
    assert mapping.tenant_ids == ("tenant-a",)
    assert mapping.data_scopes == ("ALL",)
    assert store.profile_knowledge_ids(project="biao", profile_key="biao", identity=ident, tenant=tenant) == ("kb",)


def test_registry_blocks_gray_or_runtime_when_metadata_eval_or_rollout_missing(tmp_path):
    cfg = _config(tmp_path)
    raw = cfg["rag"]["knowledge"]["kb"]
    raw["lifecycle_status"] = "gray"
    raw["eval_status"] = "missing"
    raw["metadata_schema"] = {"required": ["tenant_id"]}
    raw["rollout_status"] = "not_requested"
    store = KnowledgeRegistryStore.from_config(cfg)

    status = store.list_status(project="biao", profile_key="biao")["data"][0]

    assert status["runtime_enabled"] is False
    assert status["disabled_reason"] == "metadata_schema_incomplete"
    assert status["metadata_quality"]["metadata_schema_complete"] is False
    assert store.runtime_mappings() == []


def test_registry_data_scope_policy_blocks_provider_call_before_ragflow(tmp_path):
    store = KnowledgeRegistryStore.from_config(_config(tmp_path))
    provider = _Provider()
    registry = RagProviderRegistry()
    registry.register_provider(provider)
    for mapping in store.runtime_mappings():
        registry.register_knowledge(mapping)
    mw = RagRetrievalMiddleware(
        registry,
        {"enabled": True, "default_score_threshold": 0.0},
        rollout_policy=_enabled_rollout(tmp_path),
    )
    ctx = _ctx(data_scope="DEPT")

    asyncio.run(mw.before_model(ctx, ModelRequest(model="m", messages=[Message(role=Role.USER, content="q")])))

    assert provider.calls == 0
    assert "no_answer=true" in ctx.state[RAG_EVIDENCE_STATE_KEY]
    assert ctx.state[RAG_TRACE_STATE_KEY]["knowledge_policy_denials"][0]["reason"] == "data_scope_not_bound"


def _ident(roles=("admin",), tenant_id="tenant-a"):
    return Identity(
        user_id="admin-a",
        channel_user_id="admin-a",
        roles=list(roles),
        permissions=["*"] if "admin" in roles or "super_admin" in roles else [],
        attrs={"tenant_id": tenant_id, "tenant_source": "test", "data_scope": "ALL"},
    )


def _patch_identity(monkeypatch, ident):
    async def _fake(request, fallback_user="demo-user"):
        return ident

    monkeypatch.setattr(main, "_identity", _fake)


def test_admin_knowledge_registry_update_and_rollback_are_audited(monkeypatch, tmp_path):
    store = KnowledgeRegistryStore.from_config(_config(tmp_path))
    db = str(tmp_path / "audit.db")
    monkeypatch.setattr(main, "_KNOWLEDGE_REGISTRY", store)
    monkeypatch.setattr(main, "_REPO", SqliteRepository(db))
    monkeypatch.setattr(main, "_RUN_EVENTS", RunEventRepository(db))
    monkeypatch.setattr(main, "_refresh_rag_runtime", lambda: None)
    _patch_identity(monkeypatch, _ident())
    client = TestClient(main.app)

    listed = client.get("/v1/admin/knowledge/registry", params={"project": "biao", "profile_key": "biao"})
    assert listed.status_code == 200
    assert listed.json()["summary"]["runtime_enabled"] == 1

    updated = client.post(
        "/v1/admin/knowledge/registry/kb/update",
        json={
            "reason": "test versioned update",
            "patch": {
                "eval_status": "missing",
                "lifecycle_status": "gray",
                "api_key": "sk-should-not-persist",
            },
        },
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["version"] == 1
    assert updated.json()["data"]["runtime_enabled"] is False
    assert "sk-should-not-persist" not in json.dumps(updated.json(), ensure_ascii=False)

    rolled_back = client.post("/v1/admin/knowledge/registry/rollback", json={"reason": "restore"})
    assert rolled_back.status_code == 200
    assert client.get("/v1/admin/knowledge/registry/kb").json()["data"]["runtime_enabled"] is True

    events = main._RUN_EVENTS.list_by_thread("tenant-a", "http:admin:knowledge-registry")
    event_types = [row["event_type"] for row in events]
    assert "knowledge_registry_updated" in event_types
    assert "knowledge_registry_rollback" in event_types

    conn = sqlite3.connect(db)
    audit_payload = "\n".join(row[0] for row in conn.execute("select body from audit").fetchall())
    conn.close()
    assert "knowledge_registry_updated" in audit_payload
    assert "knowledge_registry_rollback" in audit_payload
    assert "sk-should-not-persist" not in audit_payload
