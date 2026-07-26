"""notice_search 工具：标讯问知 = 混合检索（向量+BM25+RRF+重排） + 结构化过滤 + 溯源。

实现 harness 的 Tool 协议，经 MCP server 接入。RLS：身份数据域强制地区过滤。
"""
from __future__ import annotations

from pydantic import BaseModel

from vango_harness.context import RunContext
from vango_harness.embeddings.base import EmbeddingModel
from vango_harness.messages import ToolResult
from vango_harness.rerank.base import Reranker
from vango_harness.vectorstore.base import VectorStore

from app.rag import build_acl_scope, build_rag_trace, decide_answerability, no_answer_payload
from app.projects.biao.retriever import HybridRetriever
from app.projects.biao.rls import RLS_DENIED, resolve_region_filter


class NoticeSearchArgs(BaseModel):
    """notice_search 入参契约：loop 据此校验，模型填错字段拿到精确报错。"""
    model_config = {"extra": "forbid"}
    query: str
    region: str | None = None
    industry_code: str | None = None
    top_k: int | None = None


class NoticeSearchTool:
    name = "notice_search"
    args_model = NoticeSearchArgs
    description = (
        "检索招投标标讯库，回答与招标公告相关的问题。"
        "可按地区(region)、行业大类编码(industry_code, A-T)过滤。"
        "返回标题、地区、发布日期、正文片段与来源链接。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "检索关键词或自然语言问题"},
            "region": {"type": "string", "description": "地区名筛选，如 陕西、新疆（可空）"},
            "industry_code": {"type": "string", "description": "行业大类编码 A-T（可空）"},
            "top_k": {"type": "integer", "description": "返回条数，默认 5"},
        },
        "required": ["query"],
    }

    def __init__(
        self,
        embedder: EmbeddingModel,
        store: VectorStore,
        reranker: Reranker | None = None,
        *,
        min_citations: int = 1,
        min_score: float = 0.018,
        overfetch_factor: int = 4,
    ):
        self.retriever = HybridRetriever(store, embedder, reranker)
        self.min_citations = max(1, int(min_citations or 1))
        self.min_score = float(min_score)
        self.overfetch_factor = max(1, int(overfetch_factor or 1))

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        query = (args.get("query") or "").strip()
        if not query:
            return ToolResult(tool_call_id="", content="缺少 query", is_error=True)
        top_k = int(args.get("top_k") or 5)
        where = {"region_name": args.get("region"), "industry_type_code": args.get("industry_code")}
        region, allowed = resolve_region_filter(ctx)  # RLS：身份数据域强制，fail-closed
        if not allowed:
            acl_scope = build_acl_scope(ctx, allowed=False, project="biao", reason="rls_denied")
            trace = self._empty_trace(query, acl_scope)
            decision = decide_answerability(
                [],
                trace=trace,
                min_citations=self.min_citations,
                min_score=self.min_score,
                no_candidate_reason="rls_denied",
            )
            no_answer = decision.no_answer
            if no_answer is None:
                no_answer = decide_answerability(
                    [],
                    trace=trace,
                    min_citations=self.min_citations,
                    min_score=self.min_score,
                    no_candidate_reason="rls_denied",
                ).no_answer
            if no_answer is None:
                raise RuntimeError("expected no_answer decision for RLS denial")
            return ToolResult(
                tool_call_id="",
                content=RLS_DENIED,
                is_error=True,
                meta={
                    "intent": "ask_knowledge",
                    "rls_denied": True,
                    "sources": [],
                    **no_answer_payload(no_answer),
                },
            )
        if region:
            where["region_name"] = region

        acl_scope = build_acl_scope(ctx, allowed=True, project="biao", region=region)
        hits, trace = await self.retriever.search_with_trace(
            query,
            acl_scope=acl_scope,
            min_score=self.min_score,
            overfetch_factor=self.overfetch_factor,
            top_k=top_k,
            where=where,
        )
        reason = "acl_filtered" if region else "no_candidates"
        decision = decide_answerability(
            hits,
            trace=trace,
            min_citations=self.min_citations,
            min_score=self.min_score,
            no_candidate_reason=reason,
        )
        if not decision.answerable and decision.no_answer:
            payload = no_answer_payload(decision.no_answer)
            return ToolResult(
                tool_call_id="",
                content=f"没有足够依据回答该问题：{decision.no_answer.message}",
                meta={"sources": [], "intent": "ask_knowledge", **payload},
            )

        lines, sources = [], []
        for i, h in enumerate(hits, 1):
            m = h.metadata
            snippet = h.text.replace("\n", " ")[:160]
            lines.append(
                f"[{i}] {m.get('title','')}\n"
                f"    地区:{m.get('region_name','')} 行业:{m.get('industry_type_code','')} "
                f"发布:{m.get('publish_date','')} 来源:{m.get('source_site','')} 融合分:{h.score}\n"
                f"    摘录:{snippet}\n    链接:{m.get('detail_url','')}"
            )
            sources.append({"title": m.get("title"), "url": m.get("detail_url"), "score": h.score})
        content = "检索到以下标讯（混合检索+重排）：\n\n" + "\n\n".join(lines)
        return ToolResult(
            tool_call_id="",
            content=content,
            meta={"sources": sources, "intent": "ask_knowledge", "rag_trace": trace.to_dict()},
        )

    def _empty_trace(self, query: str, acl_scope):
        return build_rag_trace(
            query,
            acl_scope=acl_scope,
            candidate_count=0,
            filtered_count=0,
            returned_hits=[],
            threshold=self.min_score,
        )
