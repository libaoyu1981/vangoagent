from __future__ import annotations

import hashlib
from collections.abc import Sequence

from vango_harness.context import RunContext
from vango_harness.vectorstore.base import SearchHit

from .types import AclScope, NoAnswer, NoAnswerReason, RagDecision, RagTrace

_MESSAGES: dict[NoAnswerReason, str] = {
    "acl_filtered": "权限过滤后没有足够标讯证据回答该问题。",
    "insufficient_citations": "可引用来源不足，不能据此回答。",
    "low_confidence": "检索结果置信度不足，不能据此回答。",
    "no_candidates": "未检索到可用于回答的标讯证据。",
    "rls_denied": "无数据域授权，已拒绝返回数据。",
}


def query_hash(query: str) -> str:
    normalized = " ".join((query or "").split()).lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def build_acl_scope(
    ctx: RunContext,
    *,
    allowed: bool,
    project: str | None = None,
    reason: str = "",
    region: str | None = None,
) -> AclScope:
    return AclScope(
        tenant_id=ctx.tenant_id or "default",
        project=project or ctx.project,
        user_id=ctx.identity.user_id,
        region=region,
        data_scope_version=ctx.tenant.data_scope_version or ctx.identity.attrs.get("data_scope_version"),
        allowed=allowed,
        reason=reason,
    )


def _source_id(hit: SearchHit) -> str:
    meta = hit.metadata or {}
    return str(meta.get("source_id") or meta.get("notice_id") or meta.get("id") or hit.id)


def build_rag_trace(
    query: str,
    *,
    acl_scope: AclScope | None,
    candidate_count: int,
    filtered_count: int,
    returned_hits: Sequence[SearchHit],
    scored_hits: Sequence[SearchHit] | None = None,
    threshold: float,
) -> RagTrace:
    score_source = scored_hits if scored_hits is not None else returned_hits
    scores = [float(h.score) for h in score_source]
    return RagTrace(
        query_hash=query_hash(query),
        candidate_count=max(0, int(candidate_count)),
        filtered_count=max(0, int(filtered_count)),
        returned_count=len(returned_hits),
        min_score=min(scores) if scores else None,
        top_score=max(scores) if scores else None,
        threshold=float(threshold),
        acl_policy_version=acl_scope.data_scope_version if acl_scope else None,
        source_ids=[_source_id(h) for h in returned_hits],
    )


def make_no_answer(reason: NoAnswerReason, trace: RagTrace, message: str | None = None) -> NoAnswer:
    return NoAnswer(reason=reason, message=message or _MESSAGES[reason], trace=trace)


def decide_answerability(
    hits: Sequence[SearchHit],
    *,
    trace: RagTrace,
    min_citations: int = 1,
    min_score: float = 0.018,
    no_candidate_reason: NoAnswerReason = "no_candidates",
) -> RagDecision:
    if trace.filtered_count <= 0:
        return RagDecision(False, trace, make_no_answer(no_candidate_reason, trace))
    if not hits:
        return RagDecision(False, trace, make_no_answer("low_confidence", trace))
    top_score = max(float(h.score) for h in hits)
    if top_score < min_score:
        return RagDecision(False, trace, make_no_answer("low_confidence", trace))
    if len(hits) < max(1, min_citations):
        return RagDecision(False, trace, make_no_answer("insufficient_citations", trace))
    return RagDecision(True, trace)


def no_answer_payload(no_answer: NoAnswer) -> dict:
    return {
        "no_answer": True,
        "no_answer_reason": no_answer.reason,
        "rag_trace": no_answer.trace.to_dict(),
    }
