import copy
import json
import sqlite3

from fastapi.testclient import TestClient

import app.gateway.main as main
from app.config.versioned import DOMAIN_RAG_KNOWLEDGE, DOMAIN_RAG_ROLLOUT, VersionedConfigStore
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.sqlite_repo import SqliteRepository
from app.rag.knowledge_registry import KnowledgeRegistryStore
from app.rag.rollout import RagRolloutStore
from vango_harness.context import Identity


def _config(tmp_path):
    return {
        "config_migration": {"enabled": True, "db": str(tmp_path / "config-versions.db")},
        "rag": {
            "registry": {"state_file": str(tmp_path / "knowledge-registry.json")},
            "rollout": {"state_file": str(tmp_path / "rollout.json")},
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
        },
    }


def _rollout_active_payload(store: RagRolloutStore):
    payload = store.file_state()
    payload["enabled"] = True
    payload["global_kill_switch"] = False
    payload["active_scope"] = {
        "tenant_ids": ["tenant-a"],
        "projects": ["biao"],
        "profile_keys": ["biao"],
        "knowledge_ids": ["kb"],
    }
    payload["last_action"] = "versioned_config_applied"
    return payload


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


def test_versioned_config_requires_approval_before_active_and_rolls_back_to_bootstrap(tmp_path):
    cfg = _config(tmp_path)
    versions = VersionedConfigStore.from_config(cfg)
    registry = KnowledgeRegistryStore.from_config(cfg)
    payload = copy.deepcopy(registry.file_state())
    payload["records"]["kb"]["enabled"] = False
    payload["records"]["kb"]["api_key"] = "sk-should-not-enter-db"

    proposed = versions.propose(DOMAIN_RAG_KNOWLEDGE, payload, actor="admin-a", reason="disable kb", file_snapshot=registry.file_state())

    assert proposed.status == "proposed"
    assert KnowledgeRegistryStore.from_config(cfg).runtime_mappings()[0].knowledge_id == "kb"
    try:
        versions.apply(DOMAIN_RAG_KNOWLEDGE, proposed.version, actor="admin-a")
        raise AssertionError("apply without approval should fail")
    except ValueError as exc:
        assert str(exc) == "config_version_not_approved"

    versions.approve(DOMAIN_RAG_KNOWLEDGE, proposed.version, actor="admin-a")
    versions.apply(DOMAIN_RAG_KNOWLEDGE, proposed.version, actor="admin-a")
    assert KnowledgeRegistryStore.from_config(cfg).runtime_mappings() == []

    rendered = sqlite3.connect(cfg["config_migration"]["db"]).execute(
        "select payload_json from versioned_configs where domain=?",
        (DOMAIN_RAG_KNOWLEDGE,),
    ).fetchone()[0]
    assert "sk-should-not-enter-db" not in rendered
    assert "api_key" not in rendered

    rollback = versions.rollback(DOMAIN_RAG_KNOWLEDGE, actor="admin-a", reason="fallback")
    assert rollback["active_version"] is None
    assert KnowledgeRegistryStore.from_config(cfg).runtime_mappings()[0].knowledge_id == "kb"


def test_rollout_policy_reads_db_active_version_and_falls_back_after_rollback(tmp_path):
    cfg = _config(tmp_path)
    versions = VersionedConfigStore.from_config(cfg)
    rollout = RagRolloutStore.from_config(cfg)
    payload = _rollout_active_payload(rollout)

    proposed = versions.propose(DOMAIN_RAG_ROLLOUT, payload, actor="admin-a", file_snapshot=rollout.file_state())
    versions.approve(DOMAIN_RAG_ROLLOUT, proposed.version, actor="admin-a")
    versions.apply(DOMAIN_RAG_ROLLOUT, proposed.version, actor="admin-a")

    active = RagRolloutStore.from_config(cfg).read()
    assert active["enabled"] is True
    assert active["source"] == "versioned_config_db"
    assert active["active_scope"]["knowledge_ids"] == ["kb"]

    versions.rollback(DOMAIN_RAG_ROLLOUT, actor="admin-a")
    fallback = RagRolloutStore.from_config(cfg).read()
    assert fallback["enabled"] is False
    assert fallback.get("source") != "versioned_config_db"


def test_admin_config_migration_write_api_fails_closed_until_p08_per_action_gate(monkeypatch, tmp_path):
    cfg = _config(tmp_path)
    config_store = VersionedConfigStore.from_config(cfg)
    registry = KnowledgeRegistryStore.from_config(cfg)
    rollout = RagRolloutStore.from_config(cfg)
    db = str(tmp_path / "audit.db")
    monkeypatch.setattr(main, "_CONFIG_STORE", config_store)
    monkeypatch.setattr(main, "_KNOWLEDGE_REGISTRY", registry)
    monkeypatch.setattr(main, "_RAG_ROLLOUT", rollout)
    monkeypatch.setattr(main, "_REPO", SqliteRepository(db))
    monkeypatch.setattr(main, "_RUN_EVENTS", RunEventRepository(db))
    monkeypatch.setattr(main, "_refresh_rag_runtime", lambda: None)
    _patch_identity(monkeypatch, _ident())
    client = TestClient(main.app)

    payload = copy.deepcopy(registry.file_state())
    payload["records"]["kb"]["enabled"] = False
    payload["records"]["kb"]["secret"] = "sk-admin-secret"

    proposed = client.post(
        "/v1/admin/config/migration/propose",
        json={"domain": DOMAIN_RAG_KNOWLEDGE, "payload": payload, "reason": "disable kb"},
    )
    assert proposed.status_code == 501
    proposed_body = proposed.json()
    assert proposed_body["detail"] == "unsupported_stage0_action"
    assert proposed_body["disposition"] == "fail_closed"
    assert proposed_body["action_code"] == "config.migration.propose"
    assert "sk-admin-secret" not in json.dumps(proposed.json(), ensure_ascii=False)

    rejected_apply = client.post(
        "/v1/admin/config/migration/apply",
        json={"domain": DOMAIN_RAG_KNOWLEDGE, "version": 1, "reason": "should fail"},
    )
    assert rejected_apply.status_code == 501
    assert rejected_apply.json()["action_code"] == "config.migration.apply"

    approved = client.post(
        "/v1/admin/config/migration/approve",
        json={"domain": DOMAIN_RAG_KNOWLEDGE, "version": 1, "reason": "approved"},
    )
    assert approved.status_code == 501
    assert approved.json()["action_code"] == "config.migration.approve"

    diff = client.get("/v1/admin/config/migration/diff", params={"domain": DOMAIN_RAG_KNOWLEDGE})
    assert diff.status_code == 200
    assert diff.json()["data"]["domain"] == DOMAIN_RAG_KNOWLEDGE

    rolled_back = client.post(
        "/v1/admin/config/migration/rollback",
        json={"domain": DOMAIN_RAG_KNOWLEDGE, "reason": "rollback to bootstrap"},
    )
    assert rolled_back.status_code == 501
    assert rolled_back.json()["action_code"] == "config.migration.rollback"

    events = main._RUN_EVENTS.list_by_thread("tenant-a", "http:admin:config-migration")
    event_types = [row["event_type"] for row in events]
    assert "config_change_proposed" not in event_types
    assert "config_change_approved" not in event_types
    assert "config_change_applied" not in event_types
    assert "config_change_rollback" not in event_types

    conn = sqlite3.connect(db)
    audit_payload = "\n".join(row[0] for row in conn.execute("select body from audit").fetchall())
    conn.close()
    assert "config_change_applied" not in audit_payload
    assert "config_change_rollback" not in audit_payload
    assert "sk-admin-secret" not in audit_payload
