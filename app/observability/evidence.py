from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from vango_harness.secrets.redaction import redact_mapping

OBSERVER_SCHEMA_VERSION = "p1-4.observer.v1"
EVIDENCE_SCHEMA_VERSION = "p1-4.evidence.v1"

_SECRET_KEY_RE = re.compile(r"(api[_-]?key|token|secret|password|credential|authorization|cookie)", re.I)
_SECRET_VALUE_RE = re.compile(r"(Bearer\s+[A-Za-z0-9._~+/=-]+|sk-[A-Za-z0-9._-]{6,}|RAGFLOW_API_KEY)", re.I)
_SENSITIVE_TEXT_KEYS = {
    "answer",
    "answer_preview",
    "arguments",
    "args",
    "content",
    "delta",
    "delta_content",
    "delta_reasoning",
    "input",
    "message",
    "messages",
    "prompt",
    "query",
    "question",
    "response",
    "result",
    "text",
}
_SAFE_ID_KEYS = {
    "approval_id",
    "chunk_id",
    "counter",
    "decision",
    "document_id",
    "evidence_hash",
    "event_type",
    "knowledge_id",
    "provider",
    "source_id",
    "status",
    "tool_call_id",
    "tool_name",
}
_RAG_EVENT_TYPES = {
    "rag_provider_allowed",
    "rag_provider_blocked",
    "rag_retrieval_started",
    "rag_retrieval_completed",
    "rag_provider_failed",
    "rag_no_answer",
    "rag_citations_validated",
    "rag_answer_citations_validated",
    "rag_prompt_injection_suspected",
}


def observer_contract() -> dict[str, Any]:
    return {
        "schema_version": OBSERVER_SCHEMA_VERSION,
        "families": {
            "audit": ["run_evidence_exported"],
            "approval": ["approval_requested", "approval_resolved", "approval_committed", "approval_failed"],
            "budget": ["budget_started", "budget_consumed", "budget_blocked", "budget_kill_switch"],
            "memory": ["memory_recall", "memory_candidate_proposed", "memory_approved", "memory_rejected", "memory_deleted", "memory_expired", "memory_exported"],
            "model": ["model_request", "model_chunk", "model_call_started", "model_call_finished", "model_call_error"],
            "rag": sorted(_RAG_EVENT_TYPES),
            "run": ["run_started", "final", "error"],
            "tool": ["tool_call_requested", "tool_started", "tool_finished"],
        },
        "sanitization": {
            "full_prompt_or_answer_exported": False,
            "secret_material_exported": False,
            "tool_arguments_exported": "keys_and_hash_only",
            "rag_chunk_body_exported": False,
            "rag_evidence_fields": ["source_id", "document_id", "chunk_id", "content_hash", "redacted_preview"],
        },
        "audit_anchor": {
            "run_events_chain": "none",
            "anchor_chain": "audit.append_audit_chained",
            "verifiable_fields": ["run_id", "thread_id", "event_hashes", "evidence_hash"],
        },
    }


def build_observability_summary(events: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    rows = sorted((dict(row) for row in events), key=lambda row: (str(row.get("created_at") or ""), int(row.get("seq") or 0)))
    type_counts = Counter(str(row.get("event_type") or "unknown") for row in rows)
    family_counts = Counter(event_family(str(row.get("event_type") or "")) for row in rows)
    run_ids = {str(row.get("run_id")) for row in rows if row.get("run_id")}
    provider_counts: Counter[str] = Counter()
    tool_counts: Counter[str] = Counter()
    model_counts: Counter[str] = Counter()
    budget_consumed: defaultdict[str, float] = defaultdict(float)
    rag_metrics = {
        "retrieval_count": 0,
        "no_answer_count": 0,
        "citation_validation_count": 0,
        "answer_citation_validation_count": 0,
        "citation_insufficient_count": 0,
        "prompt_injection_suspected_count": 0,
        "prompt_injection_blocked_chunks": 0,
        "provider_failed_count": 0,
        "provider_blocked_count": 0,
        "post_filter_denied": 0,
        "acl_leak_count": 0,
        "candidate_count": 0,
        "returned_source_count": 0,
    }
    approval_metrics = {"requested": 0, "resolved": 0, "committed": 0, "failed": 0}
    tool_metrics = {"requested": 0, "started": 0, "finished": 0, "failed": 0}
    memory_metrics = {"recall_count": 0, "injected_count": 0, "candidate_count": 0, "approved": 0, "rejected": 0, "deleted": 0, "expired": 0}

    for row in rows:
        event_type = str(row.get("event_type") or "")
        payload = _payload(row)
        provider = _str(payload.get("provider"))
        if provider:
            provider_counts[provider] += 1
        model = _str(payload.get("model"))
        if model:
            model_counts[model] += 1
        tool_name = _str(payload.get("tool_name") or payload.get("name"))
        if tool_name:
            tool_counts[tool_name] += 1

        if event_type == "tool_call_requested":
            tool_metrics["requested"] += 1
        elif event_type == "tool_started":
            tool_metrics["started"] += 1
        elif event_type == "tool_finished":
            tool_metrics["finished"] += 1
            if payload.get("is_error"):
                tool_metrics["failed"] += 1
        elif event_type == "approval_requested":
            approval_metrics["requested"] += 1
        elif event_type == "approval_resolved":
            approval_metrics["resolved"] += 1
        elif event_type == "approval_committed":
            approval_metrics["committed"] += 1
        elif event_type == "approval_failed":
            approval_metrics["failed"] += 1
        elif event_type == "budget_consumed":
            budget_consumed[str(payload.get("counter") or "unknown")] += _num(payload.get("amount"), 0.0)
        elif event_type == "rag_retrieval_completed":
            rag_metrics["retrieval_count"] += 1
            rag_metrics["candidate_count"] += int(_num(payload.get("candidate_count"), 0))
            rag_metrics["post_filter_denied"] += int(_num(payload.get("post_filter_denied"), 0))
            rag_metrics["acl_leak_count"] += int(_num(payload.get("acl_leak_count"), 0))
            source_ids = payload.get("source_ids")
            if isinstance(source_ids, list):
                rag_metrics["returned_source_count"] += len(source_ids)
        elif event_type == "rag_no_answer":
            rag_metrics["no_answer_count"] += 1
            rag_metrics["acl_leak_count"] += int(_num(payload.get("acl_leak_count"), 0))
        elif event_type == "rag_citations_validated":
            rag_metrics["citation_validation_count"] += 1
            rag_metrics["acl_leak_count"] += int(_num(payload.get("acl_leak_count"), 0))
        elif event_type == "rag_answer_citations_validated":
            rag_metrics["answer_citation_validation_count"] += 1
            rag_metrics["citation_insufficient_count"] += int(_num(payload.get("citation_insufficient_count"), 0))
            rag_metrics["acl_leak_count"] += int(_num(payload.get("acl_leak_count"), 0))
        elif event_type == "rag_prompt_injection_suspected":
            rag_metrics["prompt_injection_suspected_count"] += 1
            rag_metrics["prompt_injection_blocked_chunks"] += int(_num(payload.get("finding_count"), 0))
        elif event_type == "rag_provider_failed":
            rag_metrics["provider_failed_count"] += 1
        elif event_type == "rag_provider_blocked":
            rag_metrics["provider_blocked_count"] += 1
        elif event_type == "memory_recall":
            memory_metrics["recall_count"] += 1
            if payload.get("decision") == "injected":
                memory_metrics["injected_count"] += 1
                memory_metrics["candidate_count"] += len(payload.get("memory_ids") or [])
        elif event_type == "memory_candidate_proposed":
            memory_metrics["candidate_count"] += 1
        elif event_type == "memory_approved":
            memory_metrics["approved"] += 1
        elif event_type == "memory_rejected":
            memory_metrics["rejected"] += 1
        elif event_type == "memory_deleted":
            memory_metrics["deleted"] += 1
        elif event_type == "memory_expired":
            memory_metrics["expired"] += 1

    return {
        "schema_version": OBSERVER_SCHEMA_VERSION,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "window": {
            "event_count": len(rows),
            "run_count": len(run_ids),
            "first_event_at": rows[0].get("created_at") if rows else None,
            "last_event_at": rows[-1].get("created_at") if rows else None,
        },
        "type_counts": dict(sorted(type_counts.items())),
        "family_counts": dict(sorted(family_counts.items())),
        "provider_metrics": {
            "providers": dict(sorted(provider_counts.items())),
            "models": dict(sorted(model_counts.items())),
            "tools": dict(sorted(tool_counts.items())),
        },
        "rag_metrics": rag_metrics,
        "memory_metrics": memory_metrics,
        "tool_metrics": tool_metrics,
        "approval_metrics": approval_metrics,
        "budget_metrics": {
            "consumed": dict(sorted(budget_consumed.items())),
            "blocked_count": int(type_counts.get("budget_blocked", 0)),
            "kill_switch_count": int(type_counts.get("budget_kill_switch", 0)),
        },
        "recent_runs": _recent_runs(rows),
    }


def build_run_evidence(
    events: Sequence[Mapping[str, Any]],
    *,
    audit_anchor: Mapping[str, Any] | None = None,
    include_events: bool = True,
) -> dict[str, Any]:
    rows = sorted((dict(row) for row in events), key=lambda row: (int(row.get("seq") or 0), str(row.get("created_at") or "")))
    summary = build_observability_summary(rows)
    sanitized_events = [_sanitize_event(row) for row in rows]
    core = {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "run": _run_identity(rows),
        "observer_contract": observer_contract(),
        "summary": summary,
        "rag_evidence_package": _rag_evidence(rows),
        "memory_evidence_package": _memory_evidence(rows),
        "event_hashes": [str(row.get("hash") or "") for row in rows if row.get("hash")],
    }
    if include_events:
        core["events"] = sanitized_events
    core["evidence_hash"] = stable_hash(core)
    core["audit_anchor"] = dict(audit_anchor or {})
    return core


def evidence_anchor_payload(evidence: Mapping[str, Any]) -> dict[str, Any]:
    run = dict(evidence.get("run") or {})
    summary = dict(evidence.get("summary") or {})
    window = dict(summary.get("window") or {})
    return {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "run_id": run.get("run_id"),
        "thread_id": run.get("thread_id"),
        "trace_id": run.get("trace_id"),
        "project": run.get("project"),
        "agent_profile": run.get("agent_profile"),
        "event_count": window.get("event_count", 0),
        "event_hashes": list(evidence.get("event_hashes") or []),
        "evidence_hash": evidence.get("evidence_hash"),
        "rag_evidence": _anchor_rag_summary(dict(evidence.get("rag_evidence_package") or {})),
    }


def event_family(event_type: str) -> str:
    if event_type.startswith("rag_"):
        return "rag"
    if event_type.startswith("budget_"):
        return "budget"
    if event_type.startswith("approval_"):
        return "approval"
    if event_type.startswith("tool_"):
        return "tool"
    if event_type.startswith("model_"):
        return "model"
    if event_type.startswith("memory_"):
        return "memory"
    if event_type.startswith("run_evidence_"):
        return "audit"
    if event_type in {"run_started", "final", "error"}:
        return "run"
    return "runtime"


def sanitize_payload(value: Any) -> Any:
    return _sanitize_value(redact_mapping(value), ())


def public_run_event_descriptor(row: Mapping[str, Any]) -> dict[str, Any]:
    """Return the bounded, content-redacted DTO allowed by run event APIs."""
    event_type = str(row.get("event_type") or "")
    payload = _payload(row)
    return {
        "event_id": row.get("event_id"),
        "run_id": row.get("run_id"),
        "seq": row.get("seq"),
        "tenant_id": row.get("tenant_id"),
        "project": row.get("project"),
        "agent_profile": row.get("agent_profile"),
        "request_id": row.get("request_id"),
        "trace_id": row.get("trace_id"),
        "event_type": event_type,
        "family": event_family(event_type),
        "created_at": row.get("created_at"),
        "hash": row.get("hash"),
        "classification": "confidential",
        "payload_digest": stable_hash(payload),
        "payload": sanitize_payload(payload),
        "content_included": False,
    }


def stable_hash(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sanitize_event(row: Mapping[str, Any]) -> dict[str, Any]:
    event_type = str(row.get("event_type") or "")
    return {
        "event_id": row.get("event_id"),
        "run_id": row.get("run_id"),
        "seq": row.get("seq"),
        "project": row.get("project"),
        "agent_profile": row.get("agent_profile"),
        "event_type": event_type,
        "family": event_family(event_type),
        "created_at": row.get("created_at"),
        "hash": row.get("hash"),
        "payload": sanitize_payload(_payload(row)),
    }


def _sanitize_value(value: Any, path: tuple[str, ...]) -> Any:
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for key, item in value.items():
            key_s = str(key)
            key_l = key_s.lower()
            if _SECRET_KEY_RE.search(key_l):
                out[key_s] = "<redacted>"
            elif key_l in {"args", "arguments"}:
                out[key_s] = _argument_summary(item)
            elif key_l == "citations" and isinstance(item, list):
                out[key_s] = [_sanitize_citation(citation) for citation in item]
            elif key_l in _SENSITIVE_TEXT_KEYS:
                out[key_s] = _text_digest(item)
            else:
                out[key_s] = _sanitize_value(item, path + (key_s,))
        return out
    if isinstance(value, list):
        return [_sanitize_value(item, path) for item in value]
    if isinstance(value, tuple):
        return [_sanitize_value(item, path) for item in value]
    if isinstance(value, str):
        key_l = path[-1].lower() if path else ""
        # Never assume a short scalar is harmless: names, phone fragments,
        # Unicode identifiers and nested prompt text are often short too.
        if key_l in _SAFE_ID_KEYS:
            return value
        return _text_digest(value)
    return value


def _argument_summary(value: Any) -> dict[str, Any]:
    keys: list[str] = []
    if isinstance(value, Mapping):
        keys = sorted(str(key) for key in value.keys())
    return {
        "redacted": True,
        "keys": keys,
        "sha256": stable_hash(value),
    }


def _text_digest(value: Any) -> dict[str, Any]:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str) if isinstance(value, (dict, list, tuple)) else str(value)
    return {
        "redacted": True,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "chars": len(text),
    }


def _sanitize_citation(citation: Any) -> dict[str, Any]:
    if not isinstance(citation, Mapping):
        return {"redacted": True, "sha256": stable_hash(citation)}
    metadata = citation.get("metadata") if isinstance(citation.get("metadata"), Mapping) else {}
    title = str(citation.get("title") or "")
    return {
        "source_id": citation.get("source_id"),
        "knowledge_id": metadata.get("knowledge_id"),
        "document_id": metadata.get("document_id"),
        "chunk_id": metadata.get("chunk_id"),
        "score": citation.get("score"),
        "title": _preview_digest(title) if title else None,
        "url_present": bool(citation.get("url")),
        "content_included": False,
    }


def _preview_digest(text: str, limit: int = 80) -> dict[str, Any]:
    safe_text = _scrub_secret_literals(str(redact_mapping(text)))
    return {
        "redacted_preview": safe_text[:limit],
        "sha256": hashlib.sha256(safe_text.encode("utf-8")).hexdigest(),
        "chars": len(safe_text),
    }


def _looks_like_safe_scalar(value: str) -> bool:
    if len(value) <= 96 and "\n" not in value and "\r" not in value:
        if _SECRET_KEY_RE.search(value) or _SECRET_VALUE_RE.search(value):
            return False
        return True
    return False


def _scrub_secret_literals(value: str) -> str:
    return _SECRET_VALUE_RE.sub("<redacted>", value)


def _payload(row: Mapping[str, Any]) -> dict[str, Any]:
    payload = row.get("payload")
    if isinstance(payload, Mapping):
        return dict(payload)
    payload_json = row.get("payload_json")
    if isinstance(payload_json, str):
        try:
            decoded = json.loads(payload_json)
            return dict(decoded) if isinstance(decoded, Mapping) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _run_identity(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    first = rows[0] if rows else {}
    last = rows[-1] if rows else {}
    return {
        "tenant_id": first.get("tenant_id"),
        "run_id": first.get("run_id"),
        "thread_id": first.get("thread_id"),
        "trace_id": first.get("trace_id"),
        "request_id": first.get("request_id"),
        "user_present": bool(first.get("user_id")),
        "project": first.get("project"),
        "agent_profile": first.get("agent_profile"),
        "started_at": first.get("created_at"),
        "ended_at": last.get("created_at"),
    }


def _rag_evidence(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    retrievals: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    no_answers: list[dict[str, Any]] = []
    provider_events: list[dict[str, Any]] = []
    for row in rows:
        event_type = str(row.get("event_type") or "")
        if event_type not in _RAG_EVENT_TYPES:
            continue
        payload = _payload(row)
        if event_type == "rag_retrieval_completed":
            retrievals.append({
                "provider": payload.get("provider"),
                "knowledge_id": payload.get("knowledge_id"),
                "query_hash": payload.get("query_hash"),
                "candidate_count": payload.get("candidate_count", 0),
                "post_filter_allowed": payload.get("post_filter_allowed", 0),
                "post_filter_denied": payload.get("post_filter_denied", 0),
                "acl_leak_count": payload.get("acl_leak_count", 0),
                "source_ids": payload.get("source_ids") or [],
                "metrics": sanitize_payload(payload.get("metrics") or {}),
                "content_included": False,
            })
        elif event_type == "rag_citations_validated":
            for citation in payload.get("citations") or []:
                citations.append(_sanitize_citation(citation))
        elif event_type == "rag_no_answer":
            no_answers.append({
                "reason": sanitize_payload(payload.get("reason")),
                "query_hash": payload.get("query_hash"),
                "acl_leak_count": payload.get("acl_leak_count", 0),
                "trace": _rag_trace_summary(payload.get("rag_trace") or {}),
            })
        else:
            provider_events.append({
                "event_type": event_type,
                "provider": payload.get("provider"),
                "knowledge_id": payload.get("knowledge_id"),
                "knowledge_ids": payload.get("knowledge_ids"),
                "reason": sanitize_payload(payload.get("reason")),
                "query_hash": payload.get("query_hash"),
                "content_included": False,
            })
    return {
        "schema_version": "p1-4.rag-evidence.v1",
        "retrievals": retrievals,
        "citations": citations,
        "no_answers": no_answers,
        "provider_events": provider_events,
        "hard_rules": {
            "content_included": False,
            "provider_auth_included": False,
            "final_authority": "vangoagent",
        },
    }


def _rag_trace_summary(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    out = {
        "provider": value.get("provider"),
        "knowledge_ids": value.get("knowledge_ids") or [],
        "provider_allowed": value.get("provider_allowed"),
        "candidate_count": value.get("candidate_count", 0),
        "filtered_count": value.get("filtered_count", 0),
        "denied_by_post_filter": value.get("denied_by_post_filter", 0),
        "acl_leak_count": value.get("acl_leak_count", 0),
        "metadata_filters": value.get("metadata_filters") or [],
        "metrics": sanitize_payload(value.get("metrics") or {}),
    }
    return out


def _memory_evidence(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    events: list[dict[str, Any]] = []
    for row in rows:
        event_type = str(row.get("event_type") or "")
        if not event_type.startswith("memory_"):
            continue
        payload = _payload(row)
        events.append(
            {
                "event_type": event_type,
                "decision": payload.get("decision"),
                "memory_ids": payload.get("memory_ids") or ([payload.get("memory_id")] if payload.get("memory_id") else []),
                "scores": sanitize_payload(payload.get("scores") or []),
                "profile_key": payload.get("profile_key"),
                "sensitivity": payload.get("sensitivity") or [],
                "query_hash": payload.get("query_hash"),
                "content_included": False,
            }
        )
    return {
        "schema_version": "p1-8.memory-evidence.v1",
        "events": events,
        "hard_rules": {
            "content_included": False,
            "tenant_user_project_profile_scoped": True,
            "automatic_memory_committed_without_approval": False,
        },
    }


def _anchor_rag_summary(package: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "retrieval_count": len(package.get("retrievals") or []),
        "citation_count": len(package.get("citations") or []),
        "no_answer_count": len(package.get("no_answers") or []),
        "provider_event_count": len(package.get("provider_events") or []),
        "content_included": False,
    }


def _recent_runs(rows: Sequence[Mapping[str, Any]], limit: int = 10) -> list[dict[str, Any]]:
    grouped: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        run_id = str(row.get("run_id") or "")
        if run_id:
            grouped[run_id].append(row)
    recent = []
    for run_id, group in grouped.items():
        ordered = sorted(group, key=lambda row: (str(row.get("created_at") or ""), int(row.get("seq") or 0)))
        recent.append({
            "run_id": run_id,
            "thread_id": ordered[0].get("thread_id"),
            "project": ordered[0].get("project"),
            "agent_profile": ordered[0].get("agent_profile"),
            "event_count": len(ordered),
            "last_event_type": ordered[-1].get("event_type"),
            "last_event_at": ordered[-1].get("created_at"),
        })
    recent.sort(key=lambda item: str(item.get("last_event_at") or ""), reverse=True)
    return recent[:limit]


def _num(value: Any, default: float) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _str(value: Any) -> str:
    return value if isinstance(value, str) else ""
