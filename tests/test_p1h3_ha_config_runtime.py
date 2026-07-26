import copy

from fastapi.testclient import TestClient
import pytest

import app.gateway.main as main
from app.config.versioned import (
    DOMAIN_MEMORY_POLICY,
    DOMAIN_RAG_EVAL_THRESHOLDS,
    VersionedConfigStore,
    build_versioned_config_store,
)
from app.persistence.factory import build_persistence
from app.persistence.pg_repo import PG_SCHEMA_SQL, P1_CLOSE_PG_MIGRATION_SQL


def _cfg(tmp_path):
    cfg = copy.deepcopy(main.CFG)
    cfg["config_migration"] = {
        "enabled": True,
        "db": str(tmp_path / "config-versions.db"),
        "domains": [
            "rag.knowledge",
            "rag.rollout",
            "rag.eval_thresholds",
            "http_mcp.beta_servers",
            "skill.supply_chain_policy",
            "sandbox.network_exceptions",
            "memory.policy",
        ],
    }
    cfg["persistence"] = {"backend": "sqlite"}
    cfg.setdefault("rag", {})["default_score_threshold"] = 0.2
    cfg.setdefault("rag", {})["min_citations"] = 1
    return cfg


def test_runtime_reload_consumes_active_config_domains(monkeypatch, tmp_path):
    cfg = _cfg(tmp_path)
    store = VersionedConfigStore.from_config(cfg)
    memory_policy = {
        "schema_version": "p1-8.memory-policy.v1",
        "automatic_memory_committed_without_approval": False,
        "injection_statuses": ["approved", "pinned"],
        "profile_scope_required": True,
    }
    thresholds = {
        "schema_version": "p1-close.rag-eval-thresholds.v1",
        "default_score_threshold": 0.77,
        "min_citations": 3,
        "thresholds": {"acl_leak_count": 0, "secret_leak_count": 0},
    }
    for domain, payload in ((DOMAIN_MEMORY_POLICY, memory_policy), (DOMAIN_RAG_EVAL_THRESHOLDS, thresholds)):
        proposed = store.propose(domain, payload, actor="admin-a")
        store.approve(domain, proposed.version, actor="admin-a")
        store.apply(domain, proposed.version, actor="admin-a")

    monkeypatch.setattr(main, "CFG", cfg)
    monkeypatch.setattr(main, "_CONFIG_STORE", store)
    monkeypatch.setattr(main, "_EFFECTIVE_CFG", copy.deepcopy(cfg))
    monkeypatch.setattr(main, "_CONFIG_RUNTIME_STATE", {"generation": 0, "domains": {}, "errors": []})
    monkeypatch.setattr(main, "_RUNTIME_DRAINING", False)
    monkeypatch.setattr(main, "_BUDGET_POLICY", main.BudgetPolicy.from_config(cfg.get("budget", {})))
    monkeypatch.setattr(main, "_KNOWLEDGE_REGISTRY", main.KnowledgeRegistryStore.from_config(cfg, config_store=store))
    monkeypatch.setattr(main, "_RAG_ROLLOUT", main.RagRolloutStore.from_config(cfg, config_store=store))
    monkeypatch.setattr(main, "_RAG_REGISTRY", main.build_rag_registry(cfg, config_store=store))

    status = main._reload_runtime_config(fail_closed=True)

    assert status["generation"] == 1
    assert status["domains"][DOMAIN_MEMORY_POLICY]["source"] == "versioned_config_db"
    assert main._memory_policy()["source"] == "versioned_config_db"
    assert main._memory_policy()["injection_statuses"] == ["approved", "pinned"]
    assert main._EFFECTIVE_CFG["rag"]["default_score_threshold"] == 0.77
    assert main._EFFECTIVE_CFG["rag"]["min_citations"] == 3


def test_runtime_drain_blocks_chat_and_readiness(monkeypatch):
    monkeypatch.setattr(main, "_RUNTIME_DRAINING", True)
    client = TestClient(main.app)

    chat = client.post("/v1/chat", json={"message": "hello"})
    ready = client.get("/ready")

    assert chat.status_code == 503
    assert chat.json()["detail"] == "runtime_draining"
    assert ready.status_code == 503
    assert "runtime_draining" in ready.json()["dependencies"]["runtime_config"]["failed_gates"]


def test_pg_schema_and_factory_cover_approval_and_versioned_config(tmp_path):
    sql = (PG_SCHEMA_SQL + P1_CLOSE_PG_MIGRATION_SQL).lower()

    assert "create table if not exists approval_requests" in sql
    assert "create table if not exists versioned_configs" in sql
    assert "unique(tenant_id, project, tool_name, idempotency_key)" in sql

    cfg = {
        "security": {"audit_db": str(tmp_path / "audit.db"), "audit_hmac_secret": ""},
        "sessions": {"db": str(tmp_path / "sessions.db")},
        "memory": {"db": str(tmp_path / "memory.db")},
        "persistence": {"backend": "sqlite"},
    }
    bundle = build_persistence(cfg)
    assert bundle.approvals_backend == "sqlite"


def test_versioned_config_pg_backend_requires_pool(tmp_path):
    cfg = _cfg(tmp_path)
    cfg["config_migration"]["backend"] = "pg"

    with pytest.raises(ValueError, match="requires a configured PG persistence pool"):
        build_versioned_config_store(cfg)
