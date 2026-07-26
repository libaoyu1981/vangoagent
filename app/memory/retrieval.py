from __future__ import annotations

from typing import Any

import jieba
from rank_bm25 import BM25Okapi

RRF_K = 60


def tokenize(text: str) -> list[str]:
    return [word for word in jieba.lcut(text or "") if word.strip()]


def bm25_rank(query: str, rows: list[dict[str, Any]], *, text_key: str = "content", top_k: int = 20) -> list[tuple[int, float]]:
    if not rows:
        return []
    corpus = [tokenize(str(row.get(text_key) or "")) for row in rows]
    bm25 = BM25Okapi(corpus)
    scores = bm25.get_scores(tokenize(query))
    order = sorted(range(len(scores)), key=lambda i: -float(scores[i]))[:top_k]
    return [(idx, float(scores[idx])) for idx in order if float(scores[idx]) > 0]


def rrf_fuse(
    dense: list[tuple[int, float]],
    lexical: list[tuple[int, float]],
    *,
    top_k: int,
    rrf_k: int = RRF_K,
) -> list[tuple[int, float]]:
    dense_rank = {idx: rank for rank, (idx, _score) in enumerate(dense)}
    lexical_rank = {idx: rank for rank, (idx, _score) in enumerate(lexical)}
    ids = set(dense_rank) | set(lexical_rank)

    def score(idx: int) -> float:
        return 1.0 / (rrf_k + dense_rank.get(idx, 10**9)) + 1.0 / (rrf_k + lexical_rank.get(idx, 10**9))

    fused = sorted(ids, key=lambda item: -score(item))
    return [(idx, round(score(idx), 6)) for idx in fused[:top_k]]
