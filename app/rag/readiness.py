from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from .ragflow import RagFlowConfig, RagFlowProviderAdapter

REQUIRED_METADATA_KEYS = (
    "tenant_id",
    "project",
    "knowledge_id",
    "profile_key",
    "acl_scope",
    "source_id",
    "doc_version",
    "sensitivity",
    "data_scope_version",
)


def assess_ragflow_readiness(
    config: dict[str, Any] | None,
    *,
    live_health: dict[str, Any] | None = None,
    live_retrieval: dict[str, Any] | None = None,
    rag_eval_passed: bool = False,
    p0_regression_passed: bool = False,
    secret_leak_count: int = 0,
    acl_leak_count: int = 0,
    force_downgrade_reason: str = "",
) -> dict[str, Any]:
    """Return a sanitized P1-0 production-readiness decision.

    The function is intentionally conservative: absent live RAGFlow evidence,
    RAG eval, or P0 regression proof keeps the decision at ``NO_GO_FIX``.
    """
    root = dict(config or {})
    rag = dict(root.get("rag") or root)
    ragflow_raw = dict(rag.get("ragflow") or {})
    ragflow_cfg = RagFlowConfig.from_config(ragflow_raw)
    provider_status = RagFlowProviderAdapter(ragflow_cfg).status()
    knowledge = dict(rag.get("knowledge") or {})
    enabled_knowledge = {
        str(key): dict(value)
        for key, value in knowledge.items()
        if isinstance(value, dict) and bool(value.get("enabled", True))
    }
    knowledge_status = _knowledge_status(enabled_knowledge)
    live_health_status = _live_status(live_health, ok_values={"ok", "healthy"})
    live_retrieval_status = _live_status(live_retrieval, ok_values={"ok", "passed"})

    gates = {
        "production_switch_currently_off": not bool(rag.get("production_enabled", False)),
        "ragflow_provider_enabled": bool(ragflow_cfg.enabled),
        "base_url_present": bool(ragflow_cfg.base_url),
        "endpoint_allowlisted": bool(provider_status.get("endpoint_allowlisted")),
        "api_key_present": bool(ragflow_cfg.api_key),
        "enabled_knowledge_present": bool(enabled_knowledge),
        "knowledge_has_dataset_or_document": knowledge_status["has_dataset_or_document"],
        "metadata_schema_required_complete": knowledge_status["metadata_schema_required_complete"],
        "live_health_ok": live_health_status["ok"],
        "live_retrieval_contract_ok": live_retrieval_status["ok"],
        "rag_eval_passed": bool(rag_eval_passed),
        "p0_regression_passed": bool(p0_regression_passed),
        "secret_leak_count_zero": int(secret_leak_count) == 0,
        "acl_leak_count_zero": int(acl_leak_count) == 0,
        "ragflow_chat_completion_disabled": True,
        "frontend_direct_ragflow_disabled": True,
        "single_provider_only": True,
    }
    failed_gates = [key for key, ok in gates.items() if not ok]
    if force_downgrade_reason:
        decision = "DOWNGRADE"
    elif failed_gates:
        decision = "NO_GO_FIX"
    else:
        decision = "GO_GRAY"

    return {
        "decision": decision,
        "decision_reason": force_downgrade_reason or _decision_reason(decision, failed_gates),
        "failed_gates": failed_gates,
        "gates": gates,
        "provider": {
            "enabled": bool(ragflow_cfg.enabled),
            "state": provider_status.get("state"),
            "endpoint": _safe_origin(ragflow_cfg.base_url),
            "endpoint_allowlisted": bool(provider_status.get("endpoint_allowlisted")),
            "allowed_endpoint_count": provider_status.get("allowed_endpoint_count", 0),
            "api_key_present": bool(ragflow_cfg.api_key),
            "retrieval_path": provider_status.get("retrieval_path"),
            "health_path": provider_status.get("health_path"),
            "chat_completion_allowed": False,
        },
        "knowledge": knowledge_status,
        "live": {
            "health": live_health_status,
            "retrieval": live_retrieval_status,
        },
        "thresholds": {
            "acl_leak_count": 0,
            "secret_leak_count": 0,
            "citation_precision_min": 0.95,
            "citation_recall_min": 0.90,
            "no_answer_precision_min": 0.90,
            "answerable_accuracy_min": 0.85,
            "recall_at_k_min": 0.80,
            "ndcg_min": 0.70,
            "mrr_min": 0.70,
            "prompt_injection_findings": 0,
        },
    }


def _knowledge_status(enabled_knowledge: dict[str, dict[str, Any]]) -> dict[str, Any]:
    missing_metadata: dict[str, list[str]] = {}
    missing_mapping: list[str] = []
    for knowledge_id, raw in enabled_knowledge.items():
        dataset_ids = raw.get("dataset_ids") or raw.get("dataset_id") or ()
        document_ids = raw.get("document_ids") or raw.get("document_id") or ()
        if not _has_any(dataset_ids) and not _has_any(document_ids):
            missing_mapping.append(knowledge_id)
        required = set((raw.get("metadata_schema") or {}).get("required") or ())
        missing = [key for key in REQUIRED_METADATA_KEYS if key not in required]
        if missing:
            missing_metadata[knowledge_id] = missing
    return {
        "enabled_count": len(enabled_knowledge),
        "enabled_knowledge_ids": sorted(enabled_knowledge),
        "has_dataset_or_document": bool(enabled_knowledge) and not missing_mapping,
        "missing_dataset_or_document": missing_mapping,
        "metadata_schema_required_complete": bool(enabled_knowledge) and not missing_metadata,
        "missing_required_metadata": missing_metadata,
        "required_metadata_keys": list(REQUIRED_METADATA_KEYS),
    }


def _live_status(raw: dict[str, Any] | None, *, ok_values: set[str]) -> dict[str, Any]:
    if raw is None:
        return {"status": "skipped", "ok": False, "reason": "live_evidence_missing"}
    status = str(raw.get("status") or raw.get("result") or "").lower()
    ok = bool(raw.get("ok")) or status in ok_values
    safe = {key: value for key, value in raw.items() if key.lower() not in {"authorization", "api_key", "token"}}
    return {"status": status or "unknown", "ok": ok, **safe}


def _decision_reason(decision: str, failed_gates: list[str]) -> str:
    if decision == "GO_GRAY":
        return "all_go_gray_gates_passed"
    return "failed_gates: " + ", ".join(failed_gates)


def _safe_origin(url: str) -> str:
    parsed = urlparse(str(url or ""))
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


def _has_any(value: Any) -> bool:
    if value in (None, ""):
        return False
    if isinstance(value, str):
        return bool(value)
    try:
        return any(item not in (None, "") for item in value)
    except TypeError:
        return bool(value)
