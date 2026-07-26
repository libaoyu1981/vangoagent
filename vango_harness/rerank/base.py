"""重排器协议。dev=LLM 重排（GLM）；信创/生产换 BGE-reranker 本地交叉编码器，不动上层。"""
from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class Reranker(Protocol):
    name: str

    async def rerank(self, query: str, docs: list[str], top_k: int) -> list[tuple[int, float]]:
        """返回 [(docs 中的原始下标, 相关性分)]，按分降序，长度 <= top_k。"""
        ...
