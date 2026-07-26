from __future__ import annotations

import asyncio
import json
import sqlite3
from typing import Any

from fastapi.testclient import TestClient

import app.gateway.main as main
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.sqlite_repo import SqliteRepository
from app.rag.eval_gate import load_eval_case_specs
from app.rag.knowledge_registry import KnowledgeRegistryStore
from app.rag.middleware import RagRetrievalMiddleware
from app.rag.provider import (
    RAG_EVIDENCE_STATE_KEY,
    RAG_TRACE_STATE_KEY,
    KnowledgeMapping,
    RagChunk,
    RagProviderRegistry,
    RagRetrieveRequest,
    RagRetrieveResult,
)
from app.rag.rollout import RagRolloutPolicy, RagRolloutStore
from vango_harness.context import Identity, RunContext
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
                    knowledge_id="kb-biao",
                    document_id="doc-1",
                    chunk_id="chunk-1",
                    content="trusted tenant-a evidence",
                    score=0.91,
                    metadata={
                        "tenant_id": ctx.tenant_id,
                        "project": "biao",
                        "knowledge_id": "kb-biao",
                        "profile_key": "biao",
                        "source_id": "src-1",
                    },
                ),
            ),
            candidate_count=1,
            filtered_count=1,
            metadata_filter=request.metadata_filter,
            metrics={"mock": True},
        )

    async def health(self) -> dict[str, Any]:
        return {"status": "ok"}

    def status(self) -> dict[str, Any]:
        return {"name": self.name, "enabled": True, "state": "ready"}


def _ctx(tenant_id: str = "tenant-a", profile_key: str = "biao") -> RunContext:
    ctx = RunContext(
        run_id=f"run-{tenant_id}",
        thread_id=f"thread-{tenant_id}",
        tenant_id=tenant_id,
        identity=Identity(user_id="user-a", attrs={"tenant_id": tenant_id}),
        project="biao",
    )
    ctx.state["agent_profile"] = profile_key
    ctx.state["knowledge_ids"] = ["kb-biao"]
    ctx.state["current_message"] = "find trusted evidence"
    ctx.state[SINK_STATE_KEY] = _Sink()
    return ctx


def _registry(provider: _Provider) -> RagProviderRegistry:
    registry = RagProviderRegistry()
    registry.register_provider(provider)
    registry.register_knowledge(
        KnowledgeMapping(
            knowledge_id="kb-biao",
            provider="ragflow",
            dataset_ids=("dataset-1",),
            project="biao",
            profiles=("biao",),
            enabled=True,
        )
    )
    return registry


def _request() -> ModelRequest:
    return ModelRequest(model="m", messages=[Message(role=Role.USER, content="find trusted evidence")])


def _enabled_rollout(tmp_path) -> RagRolloutPolicy:
    store = RagRolloutStore(tmp_path / "rollout.json")
    request = store.create_request(
        {
            "tenant_ids": ["tenant-a"],
            "projects": ["biao"],
            "profile_keys": ["biao"],
            "knowledge_ids": ["kb-biao"],
        },
        actor="admin-a",
        reason="gray tenant-a",
    )
    store.approve(request["request_id"], actor="admin-a", reason="approved")
    store.enable(request["request_id"], actor="admin-a", reason="enabled")
    return RagRolloutPolicy(store)


def _passing_eval_report() -> dict[str, Any]:
    cases = []
    for spec in load_eval_case_specs("evals/rag/ragflow_p1_gate.jsonl"):
        returned = 1 if spec.case_type in {"answerable", "metadata_missing"} else 0
        cases.append(
            {
                "id": spec.case_id,
                "case_type": spec.case_type,
                "passed": True,
                "checks": {
                    "acl_leak_count_zero": True,
                    "chunk_expectation": True,
                    "metadata_complete": True,
                    "must_contain": True,
                    "must_not_contain": True,
                    "source_id_present": True,
                },
                "query_hash": spec.question_hash,
                "candidate_count": returned,
                "returned_count": returned,
                "metadata_missing_chunks": 0,
                "acl_leak_count": 0,
                "secret_leak_count": 0,
            }
        )
    return {"passed": True, "knowledge_id": "kb-biao", "cases": cases, "secret_leak_count": 0}


def _knowledge_registry_config(tmp_path, report_path) -> dict[str, Any]:
    return {
        "rag": {
            "registry": {"state_file": str(tmp_path / "knowledge-registry.json")},
            "knowledge": {
                "kb-biao": {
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
                    "eval": {"status": "passed", "report_path": str(report_path)},
                    "rollout_status": "ready_for_gray",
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


def test_non_gray_tenant_is_blocked_before_ragflow_provider_call(tmp_path):
    provider = _Provider()
    mw = RagRetrievalMiddleware(
        _registry(provider),
        {"enabled": True, "default_score_threshold": 0.0},
        rollout_policy=_enabled_rollout(tmp_path),
    )
    ctx = _ctx("tenant-b")

    asyncio.run(mw.before_model(ctx, _request()))

    assert provider.calls == 0
    assert "no_answer=true" in ctx.state[RAG_EVIDENCE_STATE_KEY]
    assert ctx.state[RAG_TRACE_STATE_KEY]["rollout"]["reason"] == "tenant_not_allowlisted"
    events = ctx.state[SINK_STATE_KEY].events
    blocked_payload = next(payload for event, payload in events if event == "rag_provider_blocked")
    assert blocked_payload["reason"] == "tenant_not_allowlisted"


def test_gray_tenant_profile_knowledge_is_allowed_and_traced(tmp_path):
    provider = _Provider()
    mw = RagRetrievalMiddleware(
        _registry(provider),
        {"enabled": True, "default_score_threshold": 0.0},
        rollout_policy=_enabled_rollout(tmp_path),
    )
    ctx = _ctx("tenant-a")

    asyncio.run(mw.before_model(ctx, _request()))

    assert provider.calls == 1
    assert "trusted tenant-a evidence" in ctx.state[RAG_EVIDENCE_STATE_KEY]
    assert ctx.state[RAG_TRACE_STATE_KEY]["provider_allowed"] is True
    assert ctx.state[RAG_TRACE_STATE_KEY]["rollout"]["reason"] == "allowlisted"
    assert any(event == "rag_provider_allowed" for event, _payload in ctx.state[SINK_STATE_KEY].events)


def test_global_kill_switch_overrides_allowlist(tmp_path):
    store = RagRolloutStore(tmp_path / "rollout.json")
    request = store.create_request(
        {
            "tenant_ids": ["tenant-a"],
            "projects": ["biao"],
            "profile_keys": ["biao"],
            "knowledge_ids": ["kb-biao"],
        },
        actor="admin-a",
        reason="gray tenant-a",
    )
    store.approve(request["request_id"], actor="admin-a", reason="approved")
    store.enable(request["request_id"], actor="admin-a", reason="enabled")
    store.disable(actor="admin-a", reason="emergency", global_kill_switch=True)
    provider = _Provider()
    mw = RagRetrievalMiddleware(
        _registry(provider),
        {"enabled": True, "default_score_threshold": 0.0},
        rollout_policy=RagRolloutPolicy(store),
    )
    ctx = _ctx("tenant-a")

    asyncio.run(mw.before_model(ctx, _request()))

    assert provider.calls == 0
    assert ctx.state[RAG_TRACE_STATE_KEY]["rollout"]["reason"] == "global_kill_switch"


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


def test_admin_rollout_requires_approval_and_records_audit_runtrace(monkeypatch, tmp_path):
    rollout = RagRolloutStore(tmp_path / "rollout.json")
    eval_report = tmp_path / "eval-source.json"
    eval_report.write_text(json.dumps(_passing_eval_report(), ensure_ascii=False), encoding="utf-8")
    db = str(tmp_path / "audit.db")
    monkeypatch.setattr(main, "_RAG_ROLLOUT", rollout)
    monkeypatch.setattr(main, "_KNOWLEDGE_REGISTRY", KnowledgeRegistryStore.from_config(_knowledge_registry_config(tmp_path, eval_report)))
    monkeypatch.setattr(main, "_REPO", SqliteRepository(db))
    monkeypatch.setattr(main, "_RUN_EVENTS", RunEventRepository(db))
    _patch_identity(monkeypatch, _ident())
    client = TestClient(main.app)

    rejected_enable = client.post(
        "/v1/admin/rag/rollout/enable",
        json={"request_id": "missing", "reason": "should fail"},
    )
    assert rejected_enable.status_code == 400

    requested = client.post(
        "/v1/admin/rag/rollout/request",
        json={
            "tenant_ids": ["tenant-a"],
            "projects": ["biao"],
            "profile_keys": ["biao"],
            "knowledge_ids": ["kb-biao"],
            "reason": "start gray",
            "ticket": "P1-1",
        },
    )
    assert requested.status_code == 200
    request_id = requested.json()["data"]["request_id"]

    approved = client.post(
        "/v1/admin/rag/rollout/approve",
        json={"request_id": request_id, "reason": "approved"},
    )
    assert approved.status_code == 200

    enabled = client.post(
        "/v1/admin/rag/rollout/enable",
        json={"request_id": request_id, "reason": "enable gray"},
    )
    assert enabled.status_code == 200
    assert enabled.json()["data"]["enabled"] is True
    assert enabled.json()["data"]["active_scope"]["tenant_ids"] == ["tenant-a"]

    disabled = client.post(
        "/v1/admin/rag/rollout/disable",
        json={"reason": "emergency", "global_kill_switch": True},
    )
    assert disabled.status_code == 200
    assert disabled.json()["data"]["global_kill_switch"] is True

    rolled_back = client.post(
        "/v1/admin/rag/rollout/rollback",
        json={"reason": "restore previous gray"},
    )
    assert rolled_back.status_code == 200
    assert rolled_back.json()["data"]["enabled"] is True
    assert rolled_back.json()["data"]["global_kill_switch"] is False

    status = client.get("/v1/admin/rag/status", params={"project": "biao", "profile_key": "biao"})
    assert status.status_code == 200
    assert status.json()["data"]["rollout"]["enabled"] is True

    events = main._RUN_EVENTS.list_by_thread("tenant-a", "http:admin:rag-rollout")
    event_types = [row["event_type"] for row in events]
    assert "rag_rollout_requested" in event_types
    assert "rag_rollout_approved" in event_types
    assert "rag_rollout_enabled" in event_types
    assert "rag_rollout_disabled" in event_types
    assert "rag_rollout_rollback" in event_types

    conn = sqlite3.connect(db)
    audit_bodies = [row[0] for row in conn.execute("select body from audit").fetchall()]
    conn.close()
    audit_payload = "\n".join(audit_bodies)
    assert "rag_rollout_enabled" in audit_payload
    assert "rag_rollout_rollback" in audit_payload
    assert "RAGFLOW_API_KEY" not in audit_payload
    assert "sk-" not in audit_payload
    parsed = [json.loads(body) for body in audit_bodies]
    assert all(item["project"] == "system" for item in parsed)
