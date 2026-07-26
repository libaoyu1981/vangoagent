"""向量库协议。dev=numpy 暴力检索；信创/上规模换 pgvector / Milvus，不动上层。"""
from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field


class VectorItem(BaseModel):
    id: str
    vector: list[float]
    text: str
    metadata: dict = Field(default_factory=dict)


class SearchHit(BaseModel):
    id: str
    score: float
    text: str
    metadata: dict = Field(default_factory=dict)


@runtime_checkable
class VectorStore(Protocol):
    def upsert(self, items: list[VectorItem]) -> None: ...

    def search(self, query_vector: list[float], top_k: int = 5, where: dict | None = None) -> list[SearchHit]:
        """where：元数据过滤（字符串值做不区分大小写子串匹配，其余等值）。"""
        ...

    def save(self, path: str) -> None: ...

    def load(self, path: str) -> None: ...

    def __len__(self) -> int: ...
