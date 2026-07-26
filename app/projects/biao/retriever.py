"""混合检索器：向量(语义) + 词法 → RRF 融合 → 可选重排。

词法路按后端自适应：
- numpy 库（小规模）：进程内 BM25(jieba 分词)
- pgvector 库（全量/上规模）：store.lexical_search(PG ILIKE)，免在内存建 BM25
两路命中均为 SearchHit，按 id 做 RRF 融合，再精排。
"""
from __future__ import annotations

import jieba
from rank_bm25 import BM25Okapi

from vango_harness.embeddings.base import EmbeddingModel
from vango_harness.rerank.base import Reranker
from vango_harness.vectorstore.base import SearchHit
from vango_harness.vectorstore.numpy_store import NumpyVectorStore
from app.rag import AclScope, build_rag_trace

_RRF_K = 60


def _tok(s: str) -> list[str]:
    return [w for w in jieba.lcut(s or "") if w.strip()]


class HybridRetriever:
    def __init__(self, store, embedder: EmbeddingModel, reranker: Reranker | None = None,
                 dense_k: int = 20, bm25_k: int = 20, rerank_pool: int = 12):
        self.store = store
        self.embedder = embedder
        self.reranker = reranker
        self.dense_k = dense_k
        self.bm25_k = bm25_k
        self.rerank_pool = rerank_pool
        self.pg = hasattr(store, "lexical_search")  # PG 后端自带词法
        if not self.pg:
            items = store.items()
            self._ids = [i for i, _, _ in items]
            self._texts = [t for _, t, _ in items]
            self._metas = [m for _, _, m in items]
            self.bm25 = BM25Okapi([_tok(t) for t in self._texts]) if items else None
        else:
            self.bm25 = None

    def _bm25_hits(self, query: str, where: dict | None) -> list[SearchHit]:
        if not self.bm25:
            return []
        scores = self.bm25.get_scores(_tok(query))
        idx = sorted(range(len(scores)), key=lambda i: -scores[i])[: self.bm25_k]
        hits = []
        for i in idx:
            if where and not NumpyVectorStore.match(self._metas[i], where):
                continue
            hits.append(SearchHit(id=self._ids[i], score=float(scores[i]), text=self._texts[i], metadata=self._metas[i]))
        return hits

    async def search_candidates(self, query: str, top_k: int = 5, where: dict | None = None) -> list[SearchHit]:
        qvec = (await self.embedder.embed([query]))[0]
        dense = self.store.search(qvec, top_k=self.dense_k, where=where)
        lex = self.store.lexical_search(query, self.bm25_k, where) if self.pg else self._bm25_hits(query, where)

        drank = {h.id: r for r, h in enumerate(dense)}
        lrank = {h.id: r for r, h in enumerate(lex)}
        hitmap = {h.id: h for h in lex}
        hitmap.update({h.id: h for h in dense})

        def rrf(i: str) -> float:
            return 1.0 / (_RRF_K + drank.get(i, 10**9)) + 1.0 / (_RRF_K + lrank.get(i, 10**9))

        fused = sorted(hitmap, key=lambda i: -rrf(i))
        # 按 notice_id 去重：chunk id 形如 notice_id#ci，同一标讯只保留 RRF 最高的 chunk
        # （fused 已按分降序，首次出现即最优），避免一条长标讯多 chunk 挤占 top_k
        seen: set[str] = set()
        deduped = []
        for i in fused:
            nid = i.split("#", 1)[0]
            if nid in seen:
                continue
            seen.add(nid)
            deduped.append(i)
        fused = deduped
        pool = fused[: max(top_k, self.rerank_pool)]
        if self.reranker and pool:
            order = await self.reranker.rerank(query, [hitmap[i].text for i in pool], top_k=top_k)
            result = [pool[i] for i, _ in order]
        else:
            result = fused[:top_k]
        return [SearchHit(id=i, score=round(rrf(i), 4), text=hitmap[i].text, metadata=hitmap[i].metadata)
                for i in result[:top_k]]

    async def search(self, query: str, top_k: int = 5, where: dict | None = None) -> list[SearchHit]:
        return await self.search_candidates(query, top_k=top_k, where=where)

    async def search_with_trace(
        self,
        query: str,
        *,
        acl_scope: AclScope | None = None,
        min_score: float = 0.018,
        overfetch_factor: int = 4,
        top_k: int = 5,
        where: dict | None = None,
    ):
        pool_k = max(top_k, top_k * max(1, int(overfetch_factor or 1)), self.rerank_pool)
        candidates = await self.search_candidates(query, top_k=pool_k, where=where)
        passing = [h for h in candidates if float(h.score) >= min_score]
        returned = passing[:top_k]
        trace = build_rag_trace(
            query,
            acl_scope=acl_scope,
            candidate_count=len(candidates),
            filtered_count=len(candidates),
            returned_hits=returned,
            scored_hits=candidates,
            threshold=min_score,
        )
        return returned, trace
