"""Zhipu(智谱) embedding-3 —— OpenAI 兼容 /embeddings。dev 阶段用；信创期换 BGE-M3。"""
from __future__ import annotations

import httpx


class ZhipuEmbeddingModel:
    def __init__(
        self,
        name: str,
        base_url: str,
        model: str,
        api_key: str,
        dim: int | None = None,
        batch_size: int = 16,
        timeout: float = 60.0,
        max_chars: int = 3000,
        **_,
    ):
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.dim = dim or 0
        self.batch_size = batch_size
        self.timeout = timeout
        self.max_chars = max_chars

    async def embed(self, texts: list[str]) -> list[list[float]]:
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        url = f"{self.base_url}/embeddings"
        out: list[list[float]] = []
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for i in range(0, len(texts), self.batch_size):
                batch = [t[: self.max_chars] if t else " " for t in texts[i : i + self.batch_size]]
                payload = {"model": self.model, "input": batch}
                if self.dim:
                    payload["dimensions"] = self.dim
                r = await client.post(url, headers=headers, json=payload)
                r.raise_for_status()
                data = sorted(r.json()["data"], key=lambda d: d["index"])
                vecs = [d["embedding"] for d in data]
                if vecs and not self.dim:
                    self.dim = len(vecs[0])
                out.extend(vecs)
        return out
