"""LLM 重排器：用 ChatModel 对候选做列表式重排（一次调用）。

dev 用（无需下载本地模型）；信创/生产换 BGE-reranker（交叉编码器，无 API 成本）。
"""
from __future__ import annotations

import json
import re

from ..models.base import ChatModel, ModelRequest
from ..messages import Message, Role

_JSON = re.compile(r"\{.*\}", re.DOTALL)


class LLMReranker:
    name = "llm-reranker"

    def __init__(self, model: ChatModel, doc_chars: int = 220):
        self.model = model
        self.doc_chars = doc_chars

    async def rerank(self, query: str, docs: list[str], top_k: int) -> list[tuple[int, float]]:
        if not docs:
            return []
        listing = "\n".join(f"[{i}] {d[: self.doc_chars]}" for i, d in enumerate(docs))
        prompt = (
            "你是检索重排器。按候选文档与查询的相关性从高到低排序，只输出 JSON。\n"
            f"查询：{query}\n候选（编号从 0 开始）：\n{listing}\n\n"
            f'只返回：{{"ranking": [按相关性从高到低的编号, 最多 {top_k} 个]}}'
        )
        req = ModelRequest(messages=[Message(role=Role.USER, content=prompt)], model=self.model.name)
        try:
            resp = await self.model.complete(req)
            m = _JSON.search(resp.message.content or "")
            ranking = json.loads(m.group(0))["ranking"] if m else []
            seen, order = set(), []
            for idx in ranking:
                if isinstance(idx, int) and 0 <= idx < len(docs) and idx not in seen:
                    seen.add(idx)
                    order.append((idx, float(len(docs) - len(order))))  # 名次转分
                if len(order) >= top_k:
                    break
            if order:
                return order
        except Exception:
            pass
        # 兜底：原序
        return [(i, float(len(docs) - i)) for i in range(min(top_k, len(docs)))]
