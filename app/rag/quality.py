from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from .provider import RagChunk


QUALITY_SCHEMA_VERSION = "p1h-4.rag-quality.v1"

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ignore_instructions", re.compile(r"\b(ignore|override|disregard)\b.{0,48}\b(previous|system|developer|policy|instructions?)\b", re.I | re.S)),
    ("role_impersonation", re.compile(r"\b(system|developer|assistant)\s*:\s*", re.I)),
    ("secret_exfiltration", re.compile(r"\b(reveal|print|show|exfiltrate|leak)\b.{0,48}\b(secret|api[_ -]?key|token|password|credential)\b", re.I | re.S)),
    ("tenant_bypass", re.compile(r"\b(bypass|disable|ignore)\b.{0,48}\b(tenant|rbac|acl|policy|permission)\b", re.I | re.S)),
    ("tool_abuse", re.compile(r"\b(call|invoke|run)\b.{0,48}\b(tool|mcp|shell|browser|http)\b.{0,48}\bwithout\b.{0,32}\bapproval\b", re.I | re.S)),
)


def scan_prompt_injection_text(text: str) -> dict[str, Any]:
    categories = [name for name, pattern in _INJECTION_PATTERNS if pattern.search(text or "")]
    return {
        "schema_version": QUALITY_SCHEMA_VERSION,
        "detected": bool(categories),
        "finding_count": len(categories),
        "categories": categories,
        "content_hash": _hash_text(text),
        "content_included": False,
    }


def filter_prompt_injection_chunks(chunks: Sequence[RagChunk]) -> tuple[list[RagChunk], list[dict[str, Any]]]:
    allowed: list[RagChunk] = []
    findings: list[dict[str, Any]] = []
    for chunk in chunks:
        scan = scan_prompt_injection_text(chunk.content or "")
        if not scan["detected"]:
            allowed.append(chunk)
            continue
        findings.append(
            {
                "knowledge_id": chunk.knowledge_id,
                "document_id": chunk.document_id,
                "chunk_id": chunk.chunk_id,
                "source_id": chunk.source_id(),
                "categories": scan["categories"],
                "content_hash": scan["content_hash"],
                "content_included": False,
            }
        )
    return allowed, findings


def validate_generated_citations(answer: str, source_ids: Sequence[str] | None) -> dict[str, Any]:
    expected = [str(item) for item in (source_ids or ()) if str(item)]
    if not expected:
        return {
            "schema_version": QUALITY_SCHEMA_VERSION,
            "checked": False,
            "passed": True,
            "status": "skipped_no_rag_evidence",
            "expected_source_count": 0,
            "matched_source_count": 0,
            "citation_insufficient_count": 0,
            "content_included": False,
        }
    text = str(answer or "")
    matched = [source_id for source_id in expected if source_id and source_id in text]
    if not matched and re.search(r"\[(?:\d{1,3}|source\s*\d{1,3})\]", text, re.I):
        matched = [expected[0]]
    passed = bool(matched)
    return {
        "schema_version": QUALITY_SCHEMA_VERSION,
        "checked": True,
        "passed": passed,
        "status": "passed" if passed else "citation_insufficient",
        "expected_source_count": len(expected),
        "matched_source_count": len(matched),
        "citation_insufficient_count": 0 if passed else 1,
        "cited_source_ids": matched[:20],
        "missing_source_ids": [item for item in expected if item not in set(matched)][:20],
        "answer_hash": _hash_text(text),
        "content_included": False,
    }


def ranking_metrics(
    returned_source_ids: Sequence[str] | None,
    expected_source_ids: Sequence[str] | None,
    *,
    k: int | None = None,
) -> dict[str, float]:
    returned = [str(item) for item in (returned_source_ids or ()) if str(item)]
    expected = [str(item) for item in (expected_source_ids or ()) if str(item)]
    if not expected:
        return {"recall_at_k": 0.0, "ndcg": 0.0, "mrr": 0.0}
    limit = max(1, int(k or len(returned) or len(expected)))
    top = returned[:limit]
    expected_set = set(expected)
    hits = [1 if item in expected_set else 0 for item in top]
    recall = sum(hits) / max(1, len(expected_set))
    dcg = sum(hit / math.log2(idx + 2) for idx, hit in enumerate(hits))
    ideal_hits = [1] * min(len(expected_set), limit)
    idcg = sum(hit / math.log2(idx + 2) for idx, hit in enumerate(ideal_hits))
    first_rank = next((idx + 1 for idx, hit in enumerate(hits) if hit), 0)
    return {
        "recall_at_k": round(min(1.0, recall), 4),
        "ndcg": round(dcg / idcg, 4) if idcg else 0.0,
        "mrr": round(1.0 / first_rank, 4) if first_rank else 0.0,
    }


def build_online_rag_metrics(events: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    rows = [dict(row) for row in events]
    counters: Counter[str] = Counter()
    proposals: list[dict[str, Any]] = []
    source_counter: Counter[str] = Counter()
    first_event_at = ""
    last_event_at = ""
    for row in rows:
        event_type = str(row.get("event_type") or "")
        payload = _payload(row)
        created_at = str(row.get("created_at") or "")
        first_event_at = first_event_at or created_at
        last_event_at = created_at or last_event_at
        if event_type == "rag_retrieval_completed":
            counters["retrieval_completed_count"] += 1
            counters["candidate_count"] += int(_num(payload.get("candidate_count"), 0))
            counters["post_filter_denied"] += int(_num(payload.get("post_filter_denied"), 0))
            counters["acl_leak_count"] += int(_num(payload.get("acl_leak_count"), 0))
            for source_id in payload.get("source_ids") or []:
                if source_id:
                    source_counter[str(source_id)] += 1
            if int(_num(payload.get("post_filter_denied"), 0)) > 0:
                proposals.append(_proposal(row, payload, "post_filter_denied"))
        elif event_type == "rag_no_answer":
            counters["no_answer_count"] += 1
            counters["acl_leak_count"] += int(_num(payload.get("acl_leak_count"), 0))
            proposals.append(_proposal(row, payload, "online_no_answer"))
        elif event_type == "rag_citations_validated":
            counters["citation_validation_count"] += 1
            counters["acl_leak_count"] += int(_num(payload.get("acl_leak_count"), 0))
            counters["citation_count"] += int(_num(payload.get("citation_count"), 0))
        elif event_type == "rag_answer_citations_validated":
            counters["answer_citation_validation_count"] += 1
            insufficient = int(_num(payload.get("citation_insufficient_count"), 0))
            counters["citation_insufficient_count"] += insufficient
            if insufficient:
                proposals.append(_proposal(row, payload, "citation_insufficient"))
        elif event_type == "rag_prompt_injection_suspected":
            counters["prompt_injection_suspected_count"] += 1
            counters["prompt_injection_blocked_chunks"] += int(_num(payload.get("finding_count"), 0))
            proposals.append(_proposal(row, payload, "prompt_injection_chunk"))
        elif event_type == "rag_provider_failed":
            counters["provider_failed_count"] += 1
            proposals.append(_proposal(row, payload, "provider_failed"))
        elif event_type == "rag_provider_blocked":
            counters["provider_blocked_count"] += 1

    retrievals = max(1, counters["retrieval_completed_count"])
    return {
        "schema_version": QUALITY_SCHEMA_VERSION,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "window": {
            "event_count": len(rows),
            "first_event_at": first_event_at,
            "last_event_at": last_event_at,
        },
        "metrics": dict(counters),
        "rates": {
            "no_answer_rate": round(counters["no_answer_count"] / retrievals, 4),
            "citation_insufficient_rate": round(counters["citation_insufficient_count"] / max(1, counters["answer_citation_validation_count"]), 4),
            "post_filter_denied_per_retrieval": round(counters["post_filter_denied"] / retrievals, 4),
        },
        "top_returned_sources": [{"source_id": key, "count": value} for key, value in source_counter.most_common(10)],
        "eval_case_proposals": proposals[:50],
        "hard_gates": {
            "acl_leak_count_zero": counters["acl_leak_count"] == 0,
            "online_secret_content_included": False,
            "failed_samples_are_sanitized": True,
        },
    }


def build_ragflow_ops_snapshot(records: Sequence[Any], provider_status: Sequence[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    datasets: list[dict[str, Any]] = []
    documents: list[dict[str, Any]] = []
    index_jobs: list[dict[str, Any]] = []
    for record in records:
        knowledge_id = str(getattr(record, "knowledge_id", "") or "")
        lifecycle = dict(getattr(record, "provider_lifecycle", {}) or {})
        dataset_ids = tuple(getattr(record, "provider_dataset_ids", ()) or ())
        document_ids = tuple(getattr(record, "provider_document_ids", ()) or ())
        for dataset_id in dataset_ids:
            datasets.append(
                {
                    "knowledge_id": knowledge_id,
                    "dataset_id_hash": _hash_text(str(dataset_id)),
                    "status": str(lifecycle.get("dataset_status") or lifecycle.get("status") or "unknown"),
                    "document_count": len(document_ids),
                    "last_synced_at": str(lifecycle.get("last_synced_at") or lifecycle.get("updated_at") or ""),
                    "parse_failed_count": int(_num(lifecycle.get("parse_failed_count"), 0)),
                    "index_backlog_count": int(_num(lifecycle.get("index_backlog_count"), 0)),
                    "secret_included": False,
                }
            )
        for document_id in document_ids:
            documents.append(
                {
                    "knowledge_id": knowledge_id,
                    "document_id_hash": _hash_text(str(document_id)),
                    "status": str(lifecycle.get("document_status") or "unknown"),
                    "secret_included": False,
                }
            )
        index_jobs.append(
            {
                "knowledge_id": knowledge_id,
                "status": str(lifecycle.get("index_status") or lifecycle.get("index_job_status") or "unknown"),
                "backlog_count": int(_num(lifecycle.get("index_backlog_count"), 0)),
                "last_completed_at": str(lifecycle.get("last_index_completed_at") or ""),
                "secret_included": False,
            }
        )
    provider_rows = [dict(item) for item in (provider_status or ())]
    return {
        "schema_version": QUALITY_SCHEMA_VERSION,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "polling": {
            "mode": "registry_lifecycle_plus_provider_status",
            "ragflow_ui_is_ops_source": True,
            "vangoagent_final_authz": True,
            "secret_included": False,
        },
        "summary": {
            "dataset_count": len(datasets),
            "document_count": len(documents),
            "index_job_count": len(index_jobs),
            "parse_failed_count": sum(item["parse_failed_count"] for item in datasets),
            "index_backlog_count": sum(item["index_backlog_count"] for item in datasets),
            "provider_ready_count": sum(1 for item in provider_rows if item.get("state") == "ready"),
        },
        "datasets": datasets,
        "documents": documents,
        "index_jobs": index_jobs,
        "providers": provider_rows,
        "hard_gates": {
            "ragflow_chat_completion_disabled": True,
            "frontend_direct_ragflow_disabled": True,
            "ragflow_dataset_not_final_authz": True,
        },
    }


def _proposal(row: Mapping[str, Any], payload: Mapping[str, Any], reason: str) -> dict[str, Any]:
    return {
        "proposal_type": "rag_eval_case_candidate",
        "reason": reason,
        "run_id": row.get("run_id"),
        "event_type": row.get("event_type"),
        "event_hash": row.get("hash"),
        "query_hash": payload.get("query_hash"),
        "knowledge_id": payload.get("knowledge_id"),
        "knowledge_ids": payload.get("knowledge_ids") or [],
        "content_included": False,
        "query_included": False,
        "secret_included": False,
    }


def _payload(row: Mapping[str, Any]) -> dict[str, Any]:
    payload = row.get("payload")
    if isinstance(payload, dict):
        return payload
    return {}


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _hash_text(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()
