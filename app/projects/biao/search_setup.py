"""按 vector_backend 构建 notice_search 的向量库（numpy | pgvector）。gateway 与 MCP server 共用。"""
from __future__ import annotations

from pathlib import Path


def build_search_store(cfg: dict, root):
    backend = cfg["biao"].get("vector_backend", "numpy")
    if backend == "pgvector":
        from vango_harness.vectorstore.pgvector_store import PgVectorStore
        return PgVectorStore(cfg["biao"]["pg_dsn"], dim=cfg["biao"].get("vector_dim", 2048))
    from vango_harness.vectorstore.numpy_store import NumpyVectorStore
    sp = Path(root) / cfg["biao"]["vector_store"]
    if not sp.exists():
        return None
    store = NumpyVectorStore()
    store.load(str(sp))
    return store
