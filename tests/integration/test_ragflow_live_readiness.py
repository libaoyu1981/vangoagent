from __future__ import annotations

import asyncio
import os

import pytest

from app.rag.provider import build_metadata_condition
from app.rag.ragflow import RagFlowConfig, RagFlowProviderAdapter
from app.rag.provider import RagRetrieveRequest, mapping_from_config
from app.rag.readiness import REQUIRED_METADATA_KEYS
from vango_harness.config import load_config
from vango_harness.context import Identity, RunContext


pytestmark = pytest.mark.ragflow_live


def _live_config():
    if os.environ.get("RUN_RAGFLOW_LIVE") != "1":
        pytest.skip("RUN_RAGFLOW_LIVE=1 is required for live RAGFlow tests")
    cfg = load_config(
        required=[
            "biao.pg_dsn",
            "security.rbac_model",
            "security.rbac_policy",
            "security.audit_db",
            "yudao.base_url",
            "sessions.db",
        ]
    )
    rf = (cfg.get("rag") or {}).get("ragflow") or {}
    if not rf.get("enabled"):
        pytest.skip("rag.ragflow.enabled is false")
    if not rf.get("base_url") or not rf.get("api_key"):
        pytest.skip("RAGFlow base_url/api_key is missing")
    return cfg


def _mapping(cfg):
    knowledge_id = os.environ.get("RAGFLOW_LIVE_KNOWLEDGE_ID") or ""
    for key, raw in ((cfg.get("rag") or {}).get("knowledge") or {}).items():
        if not isinstance(raw, dict) or not raw.get("enabled", True):
            continue
        if knowledge_id and key != knowledge_id:
            continue
        mapping = mapping_from_config(str(key), raw)
        if mapping.dataset_ids or mapping.document_ids:
            return mapping
    pytest.skip("enabled RAGFlow knowledge mapping with dataset/document ids is missing")


def test_live_ragflow_healthz_is_ok():
    cfg = _live_config()
    adapter = RagFlowProviderAdapter(RagFlowConfig.from_config((cfg.get("rag") or {}).get("ragflow")))

    health = asyncio.run(adapter.health())

    assert health["status"] == "ok"
    assert "api_key" not in str(health).lower()


def test_live_ragflow_retrieval_contract_and_metadata_schema():
    cfg = _live_config()
    mapping = _mapping(cfg)
    adapter = RagFlowProviderAdapter(RagFlowConfig.from_config((cfg.get("rag") or {}).get("ragflow")))
    ctx = RunContext(
        run_id="ragflow-live-test",
        thread_id="ragflow-live-test",
        tenant_id=os.environ.get("RAGFLOW_LIVE_TENANT_ID") or "tenant-a",
        identity=Identity(user_id="ragflow-live", attrs={"data_scope": "ALL"}),
        project=mapping.project or "biao",
    )
    ctx.state["agent_profile"] = os.environ.get("RAGFLOW_LIVE_PROFILE_KEY") or "biao"
    condition = build_metadata_condition(ctx, mapping)

    result = asyncio.run(
        adapter.retrieve(
            RagRetrieveRequest(
                query=os.environ.get("RAGFLOW_LIVE_QUERY") or "readiness retrieval probe",
                knowledge_ids=(mapping.knowledge_id,),
                knowledge_mappings=(mapping,),
                metadata_filter=condition,
                score_threshold=0.0,
            ),
            ctx,
        )
    )

    assert result.provider == "ragflow"
    assert result.candidate_count > 0
    for chunk in result.chunks:
        assert chunk.chunk_id
        assert chunk.document_id
        assert chunk.content
        assert chunk.score >= 0
        missing = [key for key in REQUIRED_METADATA_KEYS if key not in chunk.metadata]
        assert missing == []
