from __future__ import annotations

from app.rag.readiness import assess_ragflow_readiness


def _base_config(**overrides):
    config = {
        "rag": {
            "enabled": True,
            "production_enabled": False,
            "ragflow": {
                "enabled": False,
                "base_url": "",
                "api_key": "",
                "allowed_base_urls": ["http://127.0.0.1:9380"],
                "retrieval_path": "/api/v1/retrieval",
                "health_path": "/api/v1/system/healthz",
            },
            "knowledge": {
                "kb": {
                    "enabled": False,
                    "provider": "ragflow",
                    "dataset_ids": [],
                    "project": "biao",
                    "metadata_schema": {"required": []},
                }
            },
        }
    }
    config["rag"].update(overrides)
    return config


def test_readiness_no_go_when_ragflow_is_not_configured():
    report = assess_ragflow_readiness(_base_config())

    assert report["decision"] == "NO_GO_FIX"
    assert "ragflow_provider_enabled" in report["failed_gates"]
    assert "api_key_present" in report["failed_gates"]
    assert report["provider"]["api_key_present"] is False


def test_readiness_no_go_until_live_eval_and_regression_evidence_exist():
    report = assess_ragflow_readiness(
        _base_config(
            ragflow={
                "enabled": True,
                "base_url": "http://127.0.0.1:9380",
                "api_key": "secret-value",
                "allowed_base_urls": ["http://127.0.0.1:9380"],
                "retrieval_path": "/api/v1/retrieval",
                "health_path": "/api/v1/system/healthz",
            },
            knowledge={
                "kb": {
                    "enabled": True,
                    "provider": "ragflow",
                    "dataset_ids": ["dataset-1"],
                    "project": "biao",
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
                }
            },
        ),
        live_health={"status": "ok"},
        live_retrieval={"status": "ok"},
        rag_eval_passed=False,
        p0_regression_passed=False,
    )

    assert report["decision"] == "NO_GO_FIX"
    assert report["provider"]["endpoint"] == "http://127.0.0.1:9380"
    assert "secret-value" not in str(report)
    assert "rag_eval_passed" in report["failed_gates"]
    assert "p0_regression_passed" in report["failed_gates"]


def test_readiness_go_gray_requires_all_gates():
    report = assess_ragflow_readiness(
        _base_config(
            ragflow={
                "enabled": True,
                "base_url": "http://127.0.0.1:9380",
                "api_key": "secret-value",
                "allowed_base_urls": ["http://127.0.0.1:9380"],
                "retrieval_path": "/api/v1/retrieval",
                "health_path": "/api/v1/system/healthz",
            },
            knowledge={
                "kb": {
                    "enabled": True,
                    "provider": "ragflow",
                    "dataset_ids": ["dataset-1"],
                    "project": "biao",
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
                }
            },
        ),
        live_health={"status": "ok"},
        live_retrieval={"status": "ok"},
        rag_eval_passed=True,
        p0_regression_passed=True,
        secret_leak_count=0,
        acl_leak_count=0,
    )

    assert report["decision"] == "GO_GRAY"
    assert report["failed_gates"] == []
