"""嵌入模型协议。信创期换本地 BGE-M3 只是再实现一个 EmbeddingModel，不动上层。"""
from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class EmbeddingModel(Protocol):
    name: str
    dim: int  # 向量维度（首次嵌入后确定）

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """批量返回与 texts 同序的向量。"""
        ...
