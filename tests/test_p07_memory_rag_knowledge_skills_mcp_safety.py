from __future__ import annotations

import asyncio
import json
import sqlite3
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

import app.gateway.main as main
from app.mcp.manager import McpManager
from app.mcp.registry import load_mcp_config
from app.persistence.memory_repo import MemoryRepository
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.session_repo import SessionRepository
from app.persistence.sqlite_repo import SqliteRepository
from app.rag.knowledge_registry import KnowledgeRegistryStore
from app.rag.rollout import RagRolloutStore
from vango_harness.context import Identity
from vango_harness.skills.supply_chain import SkillSupplyChainStore


def _admin(permissions: list[str] | None = None, *, tenant_id: str = "tenant-a") -> Identity:
    return Identity(
        user_id="admin-a",
        channel_user_id="admin-a",
        roles=["admin"],
        permissions=permissions if permissions is not None else ["*"],
        attrs={"tenant_id": tenant_id, "tenant_source": "test", "data_scope": "ALL"},
    )


def _patch_identity(monkeypatch, ident: Identity):
    async def _fake(request, fallback_user="demo-user"):
        return ident

    monkeypatch.setattr(main, "_identity", _fake)


def _patch_gateway_memory(monkeypatch, tmp_path: Path, memory: MemoryRepository, ident: Identity | None = None) -> TestClient:
    db = str(tmp_path / "audit.db")
    monkeypatch.setattr(main, "_MEMORY", memory)
    monkeypatch.setattr(main, "_RUN_EVENTS", RunEventRepository(db))
    monkeypatch.setattr(main, "_REPO", SqliteRepository(db))
    monkeypatch.setattr(main, "_SESSIONS", SessionRepository(str(tmp_path / "sessions.db")))
    _patch_identity(monkeypatch, ident or _admin())
    return TestClient(main.app)


def _knowledge_config(tmp_path: Path) -> dict:
    return {
        "rag": {
            "registry": {"state_file": str(tmp_path / "knowledge-registry.json")},
            "knowledge": {
                "kb-private": {
                    "enabled": True,
                    "provider": "ragflow",
                    "project": "biao",
                    "profiles": ["biao"],
                    "dataset_ids": ["dataset-private-1"],
                    "document_ids": ["document-private-1"],
                    "tenant_ids": ["tenant-a"],
                    "data_scopes": ["ALL"],
                    "sensitivity": "internal",
                    "owner": "platform",
                    "lifecycle_status": "ready_for_gray",
                    "eval_status": "passed",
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


def _unsigned_skill_archive(tmp_path: Path, name: str) -> Path:
    archive = tmp_path / f"{name}.skill"
    skill_md = "\n".join(
        [
            "---",
            "schema_version: 2",
            f"name: {name}",
            "description: P07 unsigned skill",
            "version: 1.0.0",
            "project: biao",
            "risk_level: low",
            "security:",
            "  sandbox_profile: read_only",
            "  network_access: none",
            "---",
            "body",
        ]
    )
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("SKILL.md", skill_md)
    return archive


def _http_mcp_spec(endpoint: str, allowed_base_url: str):
    return load_mcp_config(
        {
            "servers": [
                {
                    "name": "p07_http",
                    "enabled": True,
                    "project": "biao",
                    "transport": "http",
                    "trust_level": "trusted_beta",
                    "url": endpoint,
                    "allowed_base_urls": [allowed_base_url],
                    "beta_enabled": True,
                    "beta_scope": {"tenant_ids": ["tenant-a"], "projects": ["biao"], "profile_keys": ["biao"]},
                    "auth": {"type": "none"},
                    "static_tools": [{"name": "lookup", "description": "Lookup", "parameters": {"type": "object"}}],
                    "tool_metadata": {
                        "lookup": {
                            "permission_codes": ["agent:biao:http:lookup"],
                            "risk_level": "low",
                            "side_effect": "read",
                            "sandbox_profile": "network_allowlist",
                            "network_access": "allowlist",
                            "network_allowlist": [allowed_base_url],
                        }
                    },
                }
            ]
        }
    )[0]


def test_p07_memory_routes_are_redacted_metadata_only_and_scope_guarded(monkeypatch, tmp_path):
    memory = MemoryRepository(str(tmp_path / "memory.db"))
    client = _patch_gateway_memory(monkeypatch, tmp_path, memory)
    headers = {"x-vango-project": "biao"}
    mem_id = memory.add(
        "admin-a",
        "biao",
        "user",
        "alpha",
        "alpha secret memory body",
        [1.0, 0.0],
        tenant_id="tenant-a",
        profile_key="biao",
        sensitivity="sensitive",
    )

    listed = client.get("/v1/memories", params={"profile_key": "biao", "q": "alpha"}, headers=headers)
    assert listed.status_code == 200
    row = listed.json()["data"][0]
    assert row["id"] == mem_id
    assert row["content_included"] is False
    assert "content" not in row
    assert row["reveal"]["supported"] is False

    exported = client.get("/v1/memories/export", params={"profile_key": "biao"}, headers=headers)
    assert exported.status_code == 200
    payload = exported.json()["data"]
    assert payload["content_included"] is False
    assert payload["export_supported"] is False
    assert "alpha secret memory body" not in json.dumps(payload, ensure_ascii=False)

    cross_project = client.delete(f"/v1/admin/memories/{mem_id}", params={"project": "other", "user_id": "admin-a"})
    assert cross_project.status_code in {400, 404}
    assert memory.get("admin-a", mem_id, tenant_id="tenant-a")["status"] == "approved"

    unknown_profile = client.get("/v1/memories", params={"profile_key": "missing-profile"}, headers=headers)
    assert unknown_profile.status_code == 400
    assert unknown_profile.json()["requirement"] == "P07-MEMORY-SCOPE"


def test_p07_memory_historical_no_scope_row_is_quarantined_before_delete(monkeypatch, tmp_path):
    memory = MemoryRepository(str(tmp_path / "memory.db"))
    client = _patch_gateway_memory(monkeypatch, tmp_path, memory)
    with sqlite3.connect(memory.db_path) as c:
        c.execute(
            """
            insert into memory(tenant_id,user_id,project,type,name,content,embedding,created_at,updated_at,status)
            values(?,?,?,?,?,?,?,?,?,?)
            """,
            ("tenant-a", "admin-a", "", "user", "legacy", "legacy body", "[]", "2026-07-12T00:00:00", "2026-07-12T00:00:00", "approved"),
        )
        mem_id = int(c.execute("select id from memory where name='legacy'").fetchone()[0])

    deleted = client.delete(f"/v1/admin/memories/{mem_id}", params={"project": "biao", "user_id": "admin-a"})

    assert deleted.status_code == 409
    assert deleted.json()["code"] == "MEMORY_SCOPE_INTEGRITY_ERROR"
    assert deleted.json()["quarantine"] is True
    assert memory.get("admin-a", mem_id, tenant_id="tenant-a")["status"] == "approved"


def test_p07_rag_rollout_rejects_wildcard_and_revalidates_legacy_request(monkeypatch, tmp_path):
    rollout = RagRolloutStore(tmp_path / "rollout.json")
    registry = KnowledgeRegistryStore.from_config(_knowledge_config(tmp_path))
    db = str(tmp_path / "audit.db")
    monkeypatch.setattr(main, "_RAG_ROLLOUT", rollout)
    monkeypatch.setattr(main, "_KNOWLEDGE_REGISTRY", registry)
    monkeypatch.setattr(main, "_REPO", SqliteRepository(db))
    monkeypatch.setattr(main, "_RUN_EVENTS", RunEventRepository(db))
    _patch_identity(monkeypatch, _admin())
    client = TestClient(main.app)

    wildcard = client.post(
        "/v1/admin/rag/rollout/request",
        json={"tenant_ids": ["tenant-a"], "projects": ["*"], "profile_keys": ["biao"], "knowledge_ids": ["kb-private"]},
    )
    assert wildcard.status_code == 400
    assert wildcard.json()["detail"] == "rollout_scope_wildcard_or_default_forbidden"

    legacy = rollout.create_request(
        {
            "tenant_ids": ["tenant-b"],
            "projects": ["biao"],
            "profile_keys": ["biao"],
            "knowledge_ids": ["kb-private"],
        },
        actor="legacy",
    )
    rollout.approve(legacy["request_id"], actor="legacy")
    enabled = client.post("/v1/admin/rag/rollout/enable", json={"request_id": legacy["request_id"], "reason": "must fail"})
    assert enabled.status_code == 400
    assert enabled.json()["detail"] == "rollout_tenant_scope_outside_caller"
    assert rollout.safe_status()["enabled"] is False


def test_p07_knowledge_private_provider_ids_require_explicit_r1_capability(monkeypatch, tmp_path):
    store = KnowledgeRegistryStore.from_config(_knowledge_config(tmp_path))
    monkeypatch.setattr(main, "_KNOWLEDGE_REGISTRY", store)
    _patch_identity(monkeypatch, _admin())
    client = TestClient(main.app)

    public = client.get("/v1/admin/knowledge/registry", params={"project": "biao", "profile_key": "biao"})
    assert public.status_code == 200
    rendered = json.dumps(public.json(), ensure_ascii=False)
    assert "dataset-private-1" not in rendered
    assert "document-private-1" not in rendered

    _patch_identity(monkeypatch, _admin(["agent:biao:knowledge:private:read"]))
    private = client.get("/v1/admin/knowledge/registry", params={"project": "biao", "profile_key": "biao"})
    assert private.status_code == 200
    private_rendered = json.dumps(private.json(), ensure_ascii=False)
    assert "dataset-private-1" in private_rendered
    assert "document-private-1" in private_rendered


def test_p07_unsigned_skill_is_quarantined_when_production_signature_policy_is_required(tmp_path):
    store = SkillSupplyChainStore(
        state_file=tmp_path / "state.json",
        archive_dir=tmp_path / "archives",
        policy={"require_signature": True},
    )
    archive = _unsigned_skill_archive(tmp_path, "p07-unsigned")

    proposal = store.propose(archive, filename=archive.name, actor="admin-a")

    assert proposal.status == "quarantined"
    assert proposal.scan["signature"]["status"] == "unsigned"
    assert any(item["code"] == "signature_not_verified" for item in proposal.scan["blockers"])


def test_p07_http_mcp_blocks_metadata_and_private_endpoints_before_session():
    metadata_manager = McpManager([_http_mcp_spec("http://metadata.google.internal/mcp", "http://metadata.google.internal")])
    asyncio.run(metadata_manager.discover_enabled_servers())
    assert metadata_manager.descriptors[0].enabled is False
    assert metadata_manager.descriptors[0].disabled_reason == "metadata_endpoint_blocked"
    assert metadata_manager.runtime_status()["http"]["pooled_client_count"] == 0

    private_manager = McpManager([_http_mcp_spec("http://10.0.0.5/mcp", "http://10.0.0.5")])
    asyncio.run(private_manager.discover_enabled_servers())
    assert private_manager.descriptors[0].enabled is False
    assert private_manager.descriptors[0].disabled_reason == "private_network_blocked"
    rendered = json.dumps(private_manager.safe_servers(), ensure_ascii=False)
    assert "Bearer" not in rendered
