from __future__ import annotations

from typing import Any

from vango_harness.budget import BUDGET_METER_STATE_KEY, BudgetExceeded, BudgetMeter
from vango_harness.context import RunContext
from vango_harness.messages import Role
from vango_harness.middleware.base import Middleware
from vango_harness.models.base import ModelRequest
from vango_harness.run_events import record_run_event

from .policy import build_acl_scope, build_rag_trace, decide_answerability
from .knowledge_registry import filter_mappings_for_context
from .provider import (
    RAG_EVIDENCE_STATE_KEY,
    RAG_TRACE_STATE_KEY,
    RagProviderError,
    RagProviderRegistry,
    RagRetrieveRequest,
    build_metadata_condition,
    chunks_to_evidence_block,
    post_filter_chunks,
    query_fingerprint,
)
from .quality import filter_prompt_injection_chunks, validate_generated_citations
from .readiness import assess_ragflow_readiness
from .rollout import RagRolloutPolicy, RagRolloutStore


class RagRetrievalMiddleware(Middleware):
    def __init__(
        self,
        registry: RagProviderRegistry,
        config: dict[str, Any] | None = None,
        *,
        rollout_policy: RagRolloutPolicy | None = None,
    ):
        self.registry = registry
        root_config = dict(config or {})
        self.config = dict(root_config.get("rag") or root_config)
        self.rollout_policy = rollout_policy or RagRolloutPolicy.from_config(root_config)

    async def before_model(self, ctx: RunContext, req: ModelRequest):
        if not _enabled(self.config):
            return None
        query = _current_query(ctx, req)
        if not query:
            return None
        query_hash = query_fingerprint(query)
        if ctx.state.get("rag_retrieved_for_hash") == query_hash:
            return None
        ctx.state["rag_retrieved_for_hash"] = query_hash

        knowledge_ids = tuple(str(item) for item in ctx.state.get("knowledge_ids") or () if item)
        if not knowledge_ids:
            return None
        mappings = self.registry.knowledge_for(knowledge_ids)
        if not mappings:
            await record_run_event(ctx, "rag_no_answer", {
                "reason": "knowledge_not_enabled",
                "knowledge_ids": list(knowledge_ids),
                "query_hash": query_hash,
            })
            ctx.state[RAG_EVIDENCE_STATE_KEY] = chunks_to_evidence_block([])
            return None
        mappings, knowledge_denials = filter_mappings_for_context(mappings, ctx)
        if not mappings:
            trace = {
                "provider": "ragflow",
                "knowledge_ids": list(knowledge_ids),
                "provider_allowed": False,
                "knowledge_policy_denials": knowledge_denials,
                "candidate_count": 0,
                "filtered_count": 0,
                "returned_hits": [],
                "metadata_filters": [],
                "denied_by_post_filter": 0,
                "acl_leak_count": 0,
            }
            ctx.state[RAG_TRACE_STATE_KEY] = trace
            ctx.state[RAG_EVIDENCE_STATE_KEY] = chunks_to_evidence_block([])
            await record_run_event(ctx, "rag_provider_blocked", {
                "reason": "knowledge_registry_policy_blocked",
                "knowledge_ids": list(knowledge_ids),
                "denials": knowledge_denials,
                "query_hash": query_hash,
            })
            await record_run_event(ctx, "rag_no_answer", {
                "reason": "knowledge_registry_policy_blocked",
                "query_hash": query_hash,
                "rag_trace": trace,
                "acl_leak_count": 0,
            })
            return None
        provider_names = {mapping.provider for mapping in mappings}
        if len(provider_names) > 1:
            await record_run_event(ctx, "rag_provider_blocked", {
                "reason": "multiple_providers_forbidden",
                "providers": sorted(provider_names),
                "query_hash": query_hash,
            })
            ctx.state[RAG_EVIDENCE_STATE_KEY] = chunks_to_evidence_block([])
            return None

        provider_name = next(iter(provider_names))
        rollout_decision = self.rollout_policy.decide(ctx, provider_name, mappings)
        ctx.state["rag_rollout_decision"] = rollout_decision.to_dict()
        if not rollout_decision.allowed:
            ctx.state[RAG_EVIDENCE_STATE_KEY] = chunks_to_evidence_block([])
            ctx.state[RAG_TRACE_STATE_KEY] = {
                "provider": provider_name,
                "knowledge_ids": [mapping.knowledge_id for mapping in mappings],
                "provider_allowed": False,
                "rollout": rollout_decision.to_dict(),
                "candidate_count": 0,
                "filtered_count": 0,
                "returned_hits": [],
                "metadata_filters": [],
                "denied_by_post_filter": 0,
                "acl_leak_count": 0,
            }
            await record_run_event(ctx, "rag_provider_blocked", {
                "reason": rollout_decision.reason,
                "provider": provider_name,
                "knowledge_ids": [mapping.knowledge_id for mapping in mappings],
                "query_hash": query_hash,
                "rollout": rollout_decision.to_dict(),
            })
            await record_run_event(ctx, "rag_no_answer", {
                "reason": "rollout_blocked",
                "query_hash": query_hash,
                "rag_trace": ctx.state[RAG_TRACE_STATE_KEY],
                "acl_leak_count": 0,
            })
            return None

        await record_run_event(ctx, "rag_provider_allowed", {
            "reason": rollout_decision.reason,
            "provider": provider_name,
            "knowledge_ids": [mapping.knowledge_id for mapping in mappings],
            "query_hash": query_hash,
            "rollout": rollout_decision.to_dict(),
        })

        budget_ok = await _consume_rag_budget(ctx)
        if not budget_ok:
            ctx.state[RAG_EVIDENCE_STATE_KEY] = chunks_to_evidence_block([])
            return None

        top_k = int(self.config.get("top_k") or self.config.get("default_top_k") or 5)
        threshold = float(self.config.get("score_threshold") or self.config.get("default_score_threshold") or 0.2)
        min_citations = int(self.config.get("min_citations") or 1)

        allowed_chunks = []
        denied_count = 0
        candidate_count = 0
        metadata_filters: list[dict[str, Any]] = []
        metrics: dict[str, Any] = {}

        for mapping in mappings:
            provider = self.registry.provider_for(mapping)
            metadata_filter = build_metadata_condition(ctx, mapping)
            metadata_filters.append({"knowledge_id": mapping.knowledge_id, "metadata_condition": metadata_filter})
            await record_run_event(ctx, "rag_retrieval_started", {
                "provider": provider.name,
                "knowledge_id": mapping.knowledge_id,
                "query_hash": query_hash,
                "metadata_condition": metadata_filter,
            })
            try:
                result = await provider.retrieve(
                    RagRetrieveRequest(
                        query=query,
                        knowledge_ids=(mapping.knowledge_id,),
                        knowledge_mappings=(mapping,),
                        top_k=top_k,
                        score_threshold=threshold,
                        metadata_filter=metadata_filter,
                    ),
                    ctx,
                )
            except RagProviderError as exc:
                await record_run_event(ctx, "rag_provider_failed", {
                    "provider": provider.name,
                    "knowledge_id": mapping.knowledge_id,
                    **exc.payload(),
                    "query_hash": query_hash,
                })
                continue
            candidate_count += result.candidate_count
            allowed, denied = post_filter_chunks(result.chunks, ctx, mapping)
            injection_allowed, injection_findings = filter_prompt_injection_chunks(allowed)
            denied_count += len(denied) + len(injection_findings)
            allowed_chunks.extend(injection_allowed)
            metrics[mapping.knowledge_id] = result.metrics
            if injection_findings:
                await record_run_event(ctx, "rag_prompt_injection_suspected", {
                    "provider": result.provider,
                    "knowledge_id": mapping.knowledge_id,
                    "query_hash": query_hash,
                    "finding_count": len(injection_findings),
                    "findings": injection_findings,
                    "content_included": False,
                })
            await record_run_event(ctx, "rag_retrieval_completed", {
                "provider": result.provider,
                "knowledge_id": mapping.knowledge_id,
                "query_hash": query_hash,
                "candidate_count": result.candidate_count,
                "post_filter_allowed": len(injection_allowed),
                "post_filter_denied": len(denied) + len(injection_findings),
                "prompt_injection_findings": len(injection_findings),
                "acl_leak_count": 0,
                "source_ids": [chunk.source_id() for chunk in injection_allowed],
                "metrics": result.metrics,
            })

        allowed_chunks.sort(key=lambda chunk: float(chunk.score), reverse=True)
        selected_chunks = allowed_chunks[:top_k]
        hits = [chunk.to_search_hit() for chunk in selected_chunks]
        acl_scope = build_acl_scope(ctx, allowed=True, project=ctx.project)
        trace = build_rag_trace(
            query,
            acl_scope=acl_scope,
            candidate_count=candidate_count,
            filtered_count=len(allowed_chunks),
            returned_hits=hits,
            scored_hits=[chunk.to_search_hit() for chunk in allowed_chunks],
            threshold=threshold,
        )
        decision = decide_answerability(
            hits,
            trace=trace,
            min_citations=min_citations,
            min_score=threshold,
            no_candidate_reason="acl_filtered" if candidate_count and not allowed_chunks else "no_candidates",
        )
        ctx.state[RAG_TRACE_STATE_KEY] = {
            **trace.to_dict(),
            "provider": provider_name,
            "provider_allowed": True,
            "knowledge_ids": [mapping.knowledge_id for mapping in mappings],
            "metadata_filters": metadata_filters,
            "denied_by_post_filter": denied_count,
            "metrics": metrics,
            "rollout": rollout_decision.to_dict(),
        }

        if not decision.answerable:
            ctx.state[RAG_EVIDENCE_STATE_KEY] = chunks_to_evidence_block([])
            await record_run_event(ctx, "rag_no_answer", {
                "reason": decision.no_answer.reason if decision.no_answer else "unknown",
                "query_hash": query_hash,
                "rag_trace": ctx.state[RAG_TRACE_STATE_KEY],
                "acl_leak_count": 0,
            })
            return None

        ctx.state[RAG_EVIDENCE_STATE_KEY] = chunks_to_evidence_block(selected_chunks)
        await record_run_event(ctx, "rag_citations_validated", {
            "query_hash": query_hash,
            "citation_count": len(selected_chunks),
            "citations": [chunk.citation() for chunk in selected_chunks],
            "rag_trace": ctx.state[RAG_TRACE_STATE_KEY],
            "acl_leak_count": 0,
        })
        return None

    async def after_model(self, ctx: RunContext, resp):
        content = str(getattr(resp.message, "content", "") or "")
        if not content or getattr(resp.message, "tool_calls", None):
            return None
        trace = ctx.state.get(RAG_TRACE_STATE_KEY)
        if not isinstance(trace, dict) or not trace.get("provider_allowed"):
            return None
        validation = validate_generated_citations(content, trace.get("source_ids") or [])
        await record_run_event(ctx, "rag_answer_citations_validated", {
            "query_hash": trace.get("query_hash"),
            "provider": trace.get("provider"),
            "knowledge_ids": trace.get("knowledge_ids") or [],
            "source_count": validation.get("expected_source_count", 0),
            "matched_source_count": validation.get("matched_source_count", 0),
            "citation_insufficient_count": validation.get("citation_insufficient_count", 0),
            "validation": validation,
            "content_included": False,
            "acl_leak_count": 0,
        })
        return None


def rag_admin_status(
    registry: RagProviderRegistry,
    config: dict[str, Any] | None,
    *,
    project: str | None,
    profile_key: str | None,
    config_store: Any | None = None,
) -> dict[str, Any]:
    root = dict(config or {})
    cfg = dict(root.get("rag") or root)
    status = registry.status(project=project, profile_key=profile_key)
    readiness = assess_ragflow_readiness({"rag": cfg})
    rollout = RagRolloutStore.from_config(root, config_store=config_store).safe_status()
    return {
        **status,
        "readiness": readiness,
        "rollout": rollout,
        "runtime": {
            "enabled": _enabled(cfg),
            "production_enabled": bool(cfg.get("production_enabled", False)),
            "gray_rollout_enabled": bool(rollout.get("enabled")),
            "global_kill_switch": bool(rollout.get("global_kill_switch")),
            "chat_completion_allowed": False,
            "frontend_direct_call_allowed": False,
            "provider_count_limit": 1,
            "default_top_k": int(cfg.get("top_k") or cfg.get("default_top_k") or 5),
            "score_threshold": float(cfg.get("score_threshold") or cfg.get("default_score_threshold") or 0.2),
            "min_citations": int(cfg.get("min_citations") or 1),
        },
        "hard_gates": {
            "ragflow_chat_completion_production": False,
            "frontend_direct_ragflow": False,
            "multiple_provider_runtime": False,
            "secret_plaintext_visible": False,
            "gray_rollout_requires_admin_audit": True,
            "global_kill_switch_overrides_allowlist": True,
            "p0a_p0b_budget_secret_acl_required": True,
        },
        "eval": {
            "required_before_production": True,
            "acl_leak_count_required": 0,
            "p0a_isolation_rerun_required": True,
        },
    }


def _enabled(config: dict[str, Any]) -> bool:
    return bool(config.get("enabled", False))


def _current_query(ctx: RunContext, req: ModelRequest) -> str:
    current = str(ctx.state.get("current_message") or "").strip()
    if current:
        return current
    for message in reversed(req.messages):
        if message.role == Role.USER and message.content:
            return message.content.strip()
    return ""


async def _consume_rag_budget(ctx: RunContext) -> bool:
    meter = ctx.state.get(BUDGET_METER_STATE_KEY)
    if not isinstance(meter, BudgetMeter):
        return True
    if not meter.limits.enabled:
        return True
    try:
        meter.consume("rag_calls", 1)
    except BudgetExceeded as exc:
        await record_run_event(ctx, "budget_blocked", exc.payload() | meter.summary() | {"surface": "rag_retrieval"})
        return False
    await record_run_event(ctx, "budget_consumed", {"counter": "rag_calls", "amount": 1, **meter.summary()})
    return True
