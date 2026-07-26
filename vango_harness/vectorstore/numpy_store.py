"""numpy 暴力余弦检索 —— dev 向量库（零基建）。

几千~几万向量内 <10ms，dev/小库足够。持久化用 pickle。
信创/上规模时实现一个 PgVectorStore / MilvusStore 顶上即可，调用方（检索工具）不动。
"""
from __future__ import annotations

import pickle
from pathlib import Path

import numpy as np

from .base import SearchHit, VectorItem


class NumpyVectorStore:
    def __init__(self):
        self._vecs: np.ndarray | None = None  # (N, dim) 已 L2 归一化
        self._ids: list[str] = []
        self._texts: list[str] = []
        self._meta: list[dict] = []

    def __len__(self) -> int:
        return len(self._ids)

    @staticmethod
    def _normalize(m: np.ndarray) -> np.ndarray:
        n = np.linalg.norm(m, axis=1, keepdims=True)
        n[n == 0] = 1.0
        return m / n

    def upsert(self, items: list[VectorItem]) -> None:
        if not items:
            return
        mat = self._normalize(np.array([it.vector for it in items], dtype=np.float32))
        self._vecs = mat if self._vecs is None else np.vstack([self._vecs, mat])
        self._ids.extend(it.id for it in items)
        self._texts.extend(it.text for it in items)
        self._meta.extend(it.metadata for it in items)

    @staticmethod
    def _match(meta: dict, where: dict) -> bool:
        for k, v in where.items():
            if v in (None, ""):
                continue
            mv = meta.get(k)
            if mv is None:
                return False
            if isinstance(v, str):
                if v.lower() not in str(mv).lower():
                    return False
            elif mv != v:
                return False
        return True

    def search(self, query_vector: list[float], top_k: int = 5, where: dict | None = None) -> list[SearchHit]:
        if self._vecs is None or len(self._ids) == 0:
            return []
        q = np.array(query_vector, dtype=np.float32)
        q = q / (np.linalg.norm(q) or 1.0)
        scores = self._vecs @ q  # 余弦（均已归一化）
        idx = np.argsort(-scores)
        hits: list[SearchHit] = []
        for i in idx:
            if where and not self._match(self._meta[i], where):
                continue
            hits.append(SearchHit(id=self._ids[i], score=float(scores[i]), text=self._texts[i], metadata=self._meta[i]))
            if len(hits) >= top_k:
                break
        return hits

    def items(self) -> list[tuple[str, str, dict]]:
        """导出 (id, text, metadata)，供混合检索构建 BM25 词法索引。"""
        return list(zip(self._ids, self._texts, self._meta))

    @staticmethod
    def match(meta: dict, where: dict) -> bool:
        return NumpyVectorStore._match(meta, where)

    def save(self, path: str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            pickle.dump(
                {"vecs": self._vecs, "ids": self._ids, "texts": self._texts, "meta": self._meta}, f
            )

    def load(self, path: str) -> None:
        with open(path, "rb") as f:
            d = pickle.load(f)
        self._vecs, self._ids, self._texts, self._meta = d["vecs"], d["ids"], d["texts"], d["meta"]
