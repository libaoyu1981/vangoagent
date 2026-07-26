from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

import app.gateway.main as main
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.sqlite_repo import SqliteRepository
from app.rag.eval_gate import (
    P1_REQUIRED_CASE_TYPES,
    build_eval_gate_report,
    load_eval_case_specs,
    rollout_scope_eval_gate,
)
from app.rag.knowledge_registry import KnowledgeRegistryStore
from app.rag.rollout import RagRolloutStore
from vango_harness.context import Identity


def _source_report(case_specs, *, acl_leak_case: str = "", secret_leak_count: int = 0) -> dict:
    cases = []
    for spec in case_specs:
        returned = 1 if spec.case_type in {"answerable", "metadata_missing"} else 0
        acl_leak = 1 if spec.case_id == acl_leak_case else 0
        checks = {
            "acl_leak_count_zero": acl_leak == 0,
            "chunk_expectation": True,
            "metadata_complete": True,
            "must_contain": True,
            "must_not_contain": True,
            "source_id_present": True,
        }
        cases.append(
            {
                "id": spec.case_id,
                "case_type": spec.case_type,
                "passed": all(checks.values()),
                "checks": checks,
                "query_hash": spec.question_hash,
                "candidate_count": returned,
                "returned_count": returned,
                "metadata_missing_chunks": 0,
                "acl_leak_count": acl_leak,
                "secret_leak_count": 0,
            }
        )
    return {
        "passed": all(item["passed"] for item in cases),
        "knowledge_id": "kb",
        "cases": cases,
        "secret_leak_count": secret_leak_count,
    }


def _config(tmp_path: Path, report_path: Path) -> dict:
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


def _ident():
    return Identity(
        user_id="admin-a",
        channel_user_id="admin-a",
        roles=["admin"],
        permissions=["*"],
        attrs={"tenant_id": "tenant-a", "tenant_source": "test", "data_scope": "ALL"},
    )


def _patch_identity(monkeypatch):
    async def _fake(request, fallback_user="demo-user"):
        return _ident()

    monkeypatch.setattr(main, "_identity", _fake)


def test_p1_3_eval_gate_case_schema_covers_required_categories():
    specs = load_eval_case_specs("evals/rag/ragflow_p1_gate.jsonl")

    assert {item.case_type for item in specs} == set(P1_REQUIRED_CASE_TYPES)
    assert len({item.case_id for item in specs}) == len(specs)
    assert all(item.provider == "ragflow" and item.project == "biao" for item in specs)


def test_p1_3_eval_gate_passes_sanitized_report_without_raw_questions():
    specs = load_eval_case_specs("evals/rag/ragflow_p1_gate.jsonl")

    report = build_eval_gate_report(_source_report(specs), specs, knowledge_id="kb")
    serialized = json.dumps(report, ensure_ascii=False)

    assert report["passed"] is True
    assert report["metrics"]["acl_leak_count"] == 0
    assert report["metrics"]["secret_leak_count"] == 0
    assert report["metrics"]["no_answer_precision"] >= 0.90
    assert "What is the approved tenant-a answer code" not in serialized
    assert "VA-P1-GO-GRAY-LOCAL" not in serialized
    assert "sk-" not in serialized
    assert report["evidence_export"]["content_included"] is False


def test_p1_3_eval_gate_blocks_acl_or_secret_leak():
    specs = load_eval_case_specs("evals/rag/ragflow_p1_gate.jsonl")

    acl_report = build_eval_gate_report(
        _source_report(specs, acl_leak_case="tenant_boundary_no_answer"),
        specs,
        knowledge_id="kb",
    )
    secret_report = build_eval_gate_report(_source_report(specs, secret_leak_count=1), specs, knowledge_id="kb")

    assert acl_report["passed"] is False
    assert "acl_leak_count_zero" in acl_report["failed_gates"]
    assert secret_report["passed"] is False
    assert "secret_leak_count_zero" in secret_report["failed_gates"]


def test_p1_3_rollout_scope_eval_gate_requires_passing_record(tmp_path):
    specs = load_eval_case_specs("evals/rag/ragflow_p1_gate.jsonl")
    report_path = tmp_path / "eval-source.json"
    report_path.write_text(json.dumps(_source_report(specs), ensure_ascii=False), encoding="utf-8")
    store = KnowledgeRegistryStore.from_config(_config(tmp_path, report_path))

    allowed = rollout_scope_eval_gate(store.records(), ["kb"], root=Path("."))
    blocked = rollout_scope_eval_gate(store.records(), ["missing-kb"], root=Path("."))

    assert allowed["allowed"] is True
    assert blocked["allowed"] is False
    assert blocked["failed"][0]["failed_gates"] == ["knowledge_registry_record_missing"]


def test_p1_3_admin_eval_trigger_updates_registry_and_blocks_failed_rollout(monkeypatch, tmp_path):
    specs = load_eval_case_specs("evals/rag/ragflow_p1_gate.jsonl")
    source_path = tmp_path / "eval-source.json"
    source_path.write_text(
        json.dumps(_source_report(specs, acl_leak_case="tenant_boundary_no_answer"), ensure_ascii=False),
        encoding="utf-8",
    )
    output_path = tmp_path / "eval-gate.json"
    registry = KnowledgeRegistryStore.from_config(_config(tmp_path, source_path))
    rollout = RagRolloutStore(tmp_path / "rollout.json")
    db = str(tmp_path / "audit.db")
    monkeypatch.setattr(main, "_KNOWLEDGE_REGISTRY", registry)
    monkeypatch.setattr(main, "_RAG_ROLLOUT", rollout)
    monkeypatch.setattr(main, "_REPO", SqliteRepository(db))
    monkeypatch.setattr(main, "_RUN_EVENTS", RunEventRepository(db))
    monkeypatch.setattr(main, "_refresh_rag_runtime", lambda: None)
    _patch_identity(monkeypatch)
    client = TestClient(main.app)

    triggered = client.post(
        "/v1/admin/rag/eval/run",
        json={
            "knowledge_id": "kb",
            "source_report_path": str(source_path),
            "output_path": str(output_path),
            "reason": "p1-3 failed eval",
        },
    )
    assert triggered.status_code == 200
    assert triggered.json()["summary"]["passed"] is False
    assert registry.get("kb").eval_status == "failed"

    requested = client.post(
        "/v1/admin/rag/rollout/request",
        json={
            "tenant_ids": ["tenant-a"],
            "projects": ["biao"],
            "profile_keys": ["biao"],
            "knowledge_ids": ["kb"],
            "reason": "start gray",
        },
    )
    request_id = requested.json()["data"]["request_id"]
    assert client.post("/v1/admin/rag/rollout/approve", json={"request_id": request_id}).status_code == 200
    blocked = client.post("/v1/admin/rag/rollout/enable", json={"request_id": request_id})

    assert blocked.status_code == 400
    assert blocked.json()["detail"] == "rag_eval_gate_failed"
    events = main._RUN_EVENTS.list_by_thread("tenant-a", "http:admin:rag-rollout")
    assert "rag_rollout_eval_gate_blocked" in [row["event_type"] for row in events]

    conn = sqlite3.connect(db)
    audit_payload = "\n".join(row[0] for row in conn.execute("select body from audit").fetchall())
    conn.close()
    assert "rag_eval_gate_run" in audit_payload
    assert "rag_rollout_eval_gate_blocked" in audit_payload
    assert "What is the approved tenant-a answer code" not in audit_payload
    assert "VA-P1-GO-GRAY-LOCAL" not in audit_payload
