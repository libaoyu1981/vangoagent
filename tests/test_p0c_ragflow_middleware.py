from __future__ import annotations

import asyncio
from typing import Any

from app.rag.middleware import RagRetrievalMiddleware
from app.rag.provider import (
    FILE_CENTER_MANAGED_BY,
    RAG_EVIDENCE_STATE_KEY,
    RAG_TRACE_STATE_KEY,
    KnowledgeMapping,
    RagChunk,
    RagProviderRegistry,
    RagRetrieveRequest,
    RagRetrieveResult,
    set_document_policy_checker,
)
import app.rag.provider as provider_module
from app.rag.rollout import RagRolloutPolicy, RagRolloutStore
from vango_harness.budget import BUDGET_METER_STATE_KEY, BudgetMeter, BudgetPolicy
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

    def __init__(self, chunks: list[RagChunk]):
        self.chunks = chunks
        self.calls = 0

    async def retrieve(self, request: RagRetrieveRequest, ctx: RunContext) -> RagRetrieveResult:
        self.calls += 1
        return RagRetrieveResult(
            provider=self.name,
            chunks=tuple(self.chunks),
            candidate_count=len(self.chunks),
            filtered_count=len(self.chunks),
            metadata_filter=request.metadata_filter,
            metrics={"mock": True},
        )

    async def health(self) -> dict[str, Any]:
        return {"status": "ok"}

    def status(self) -> dict[str, Any]:
        return {"name": self.name, "enabled": True, "state": "ready"}


def _ctx() -> RunContext:
    ctx = RunContext(
        run_id="r",
        thread_id="t",
        tenant_id="tenant-a",
        identity=Identity(user_id="u", attrs={"data_scope": "ALL", "data_scope_version": "v1"}),
        project="biao",
    )
    ctx.state["agent_profile"] = "biao"
    ctx.state["knowledge_ids"] = ["kb-biao"]
    ctx.state["current_message"] = "find trusted evidence"
    ctx.state[SINK_STATE_KEY] = _Sink()
    return ctx


def _mapping() -> KnowledgeMapping:
    return KnowledgeMapping(
        knowledge_id="kb-biao",
        provider="ragflow",
        dataset_ids=("dataset-1",),
        project="biao",
        profiles=("biao",),
        enabled=True,
    )


def _file_center_ctx() -> RunContext:
    ctx = RunContext(
        run_id="r-file",
        thread_id="t-file",
        tenant_id="1",
        identity=Identity(user_id="u", attrs={"data_scope": "ALL", "data_scope_version": "v1"}),
        project="yanchang",
    )
    ctx.state["agent_profile"] = "yanchang"
    ctx.state["knowledge_ids"] = ["yanchang_default_files"]
    ctx.state["current_message"] = "查询今年的供应链相关合同"
    ctx.state[SINK_STATE_KEY] = _Sink()
    return ctx


def _file_center_mapping() -> KnowledgeMapping:
    return KnowledgeMapping(
        knowledge_id="yanchang_default_files",
        provider="ragflow",
        dataset_ids=("dataset-file",),
        project="yanchang",
        profiles=(),
        enabled=True,
        metadata_schema={
            "managed_by": FILE_CENTER_MANAGED_BY,
            "source": "file_center_runtime",
        },
    )


def _registry(provider: _Provider) -> RagProviderRegistry:
    registry = RagProviderRegistry()
    registry.register_provider(provider)
    registry.register_knowledge(_mapping())
    return registry


def _file_center_registry(provider: _Provider) -> RagProviderRegistry:
    registry = RagProviderRegistry()
    registry.register_provider(provider)
    registry.register_knowledge(_file_center_mapping())
    return registry


def _allow_rollout(tmp_path) -> RagRolloutPolicy:
    store = RagRolloutStore(tmp_path / "rollout.json")
    request = store.create_request(
        {
            "tenant_ids": ["tenant-a"],
            "projects": ["biao"],
            "profile_keys": ["biao"],
            "knowledge_ids": ["kb-biao"],
        },
        actor="admin",
        reason="test rollout",
    )
    store.approve(request["request_id"], actor="admin", reason="approved")
    store.enable(request["request_id"], actor="admin", reason="enabled")
    return RagRolloutPolicy(store)


def _req() -> ModelRequest:
    return ModelRequest(model="m", messages=[Message(role=Role.USER, content="find trusted evidence")])


def test_rag_middleware_post_filters_cross_tenant_chunks_and_injects_untrusted_evidence(tmp_path):
    provider = _Provider(
        [
            RagChunk(
                provider="ragflow",
                knowledge_id="kb-biao",
                document_id="doc-1",
                chunk_id="chunk-1",
                content="tenant a trusted evidence",
                score=0.91,
                metadata={
                    "tenant_id": "tenant-a",
                    "project": "biao",
                    "knowledge_id": "kb-biao",
                    "profile_key": "biao",
                    "data_scope_version": "v1",
                    "source_id": "src-a",
                },
            ),
            RagChunk(
                provider="ragflow",
                knowledge_id="kb-biao",
                document_id="doc-2",
                chunk_id="chunk-2",
                content="tenant b leaked evidence",
                score=0.99,
                metadata={
                    "tenant_id": "tenant-b",
                    "project": "biao",
                    "knowledge_id": "kb-biao",
                    "profile_key": "biao",
                    "data_scope_version": "v1",
                    "source_id": "src-b",
                },
            ),
        ]
    )
    ctx = _ctx()
    mw = RagRetrievalMiddleware(
        _registry(provider),
        {"enabled": True, "default_score_threshold": 0.0},
        rollout_policy=_allow_rollout(tmp_path),
    )

    asyncio.run(mw.before_model(ctx, _req()))

    evidence = ctx.state[RAG_EVIDENCE_STATE_KEY]
    assert "tenant a trusted evidence" in evidence
    assert "tenant b leaked evidence" not in evidence
    assert ctx.state[RAG_TRACE_STATE_KEY]["denied_by_post_filter"] == 1
    assert ctx.state[RAG_TRACE_STATE_KEY]["source_ids"] == ["src-a"]
    events = [event for event, _payload in ctx.state[SINK_STATE_KEY].events]
    assert "rag_retrieval_completed" in events
    assert "rag_citations_validated" in events


def test_rag_middleware_budget_blocks_provider_call(tmp_path):
    provider = _Provider([])
    ctx = _ctx()
    policy = BudgetPolicy.from_config({"max_rag_calls_per_run": 0})
    ctx.state[BUDGET_METER_STATE_KEY] = BudgetMeter(policy.for_context(ctx))
    mw = RagRetrievalMiddleware(
        _registry(provider),
        {"enabled": True, "default_score_threshold": 0.0},
        rollout_policy=_allow_rollout(tmp_path),
    )

    asyncio.run(mw.before_model(ctx, _req()))

    assert provider.calls == 0
    assert "no_answer=true" in ctx.state[RAG_EVIDENCE_STATE_KEY]
    events = ctx.state[SINK_STATE_KEY].events
    assert any(event == "budget_blocked" for event, _payload in events)


def test_rag_middleware_runs_only_once_per_user_query(tmp_path):
    provider = _Provider(
        [
            RagChunk(
                provider="ragflow",
                knowledge_id="kb-biao",
                document_id="doc-1",
                chunk_id="chunk-1",
                content="trusted evidence",
                score=0.91,
                metadata={
                    "tenant_id": "tenant-a",
                    "project": "biao",
                    "knowledge_id": "kb-biao",
                    "source_id": "src-a",
                },
            )
        ]
    )
    ctx = _ctx()
    mw = RagRetrievalMiddleware(
        _registry(provider),
        {"enabled": True, "default_score_threshold": 0.0},
        rollout_policy=_allow_rollout(tmp_path),
    )

    asyncio.run(mw.before_model(ctx, _req()))
    asyncio.run(mw.before_model(ctx, _req()))

    assert provider.calls == 1


def test_file_center_runtime_mapping_bypasses_rollout_allowlist_and_uses_default_profile_metadata(tmp_path):
    provider = _Provider(
        [
            RagChunk(
                provider="ragflow",
                knowledge_id="yanchang_default_files",
                document_id="doc-file",
                chunk_id="chunk-file",
                content="供应链系统运维技术服务项目合同金额与服务范围证据",
                score=0.91,
                metadata={
                    "managed_by": FILE_CENTER_MANAGED_BY,
                    "tenant_id": "1",
                    "project": "yanchang",
                    "knowledge_id": "yanchang_default_files",
                    "profile_key": "default",
                    "acl_scope": "project:yanchang;profile:default",
                    "source_id": "file_1",
                    "doc_version": "v1",
                    "sensitivity": "internal",
                    "data_scope_version": "v1",
                },
            )
        ]
    )
    ctx = _file_center_ctx()
    mw = RagRetrievalMiddleware(
        _file_center_registry(provider),
        {"enabled": True, "default_score_threshold": 0.0},
        rollout_policy=RagRolloutPolicy(RagRolloutStore(tmp_path / "rollout-disabled.json")),
    )

    previous_checker = provider_module._DOCUMENT_POLICY_CHECKER
    set_document_policy_checker(lambda _dataset_id, _document_id, _metadata: "")
    try:
        asyncio.run(mw.before_model(ctx, _req()))
    finally:
        set_document_policy_checker(previous_checker)

    assert provider.calls == 1
    assert "no_answer=true" not in ctx.state[RAG_EVIDENCE_STATE_KEY]
    assert "source_id=file_1" in ctx.state[RAG_EVIDENCE_STATE_KEY]
    assert ctx.state[RAG_TRACE_STATE_KEY]["rollout"]["reason"] == "file_center_runtime"
    assert ctx.state[RAG_TRACE_STATE_KEY]["denied_by_post_filter"] == 0
