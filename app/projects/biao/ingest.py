"""标讯入库管道：bid_crawler.db → 切片 → Zhipu 嵌入 → numpy 向量库（持久化）。

用法：
  uv run python -m app.projects.biao.ingest            # 默认入库 300 条（demo）
  uv run python -m app.projects.biao.ingest --all      # 全量 1087 条带正文
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from vango_harness.config import load_config  # noqa: E402
from vango_harness.embeddings.zhipu import ZhipuEmbeddingModel  # noqa: E402
from vango_harness.vectorstore.base import VectorItem  # noqa: E402
from vango_harness.vectorstore.numpy_store import NumpyVectorStore  # noqa: E402
from app.projects.biao.notice_db import NoticeDB  # noqa: E402
from app.projects.biao.notice_source import NoticeRow, load_notices  # noqa: E402

CHUNK_SIZE = 700
CHUNK_OVERLAP = 100


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    text = " ".join(text.split())
    if len(text) <= size:
        return [text]
    out, i = [], 0
    while i < len(text):
        out.append(text[i : i + size])
        i += size - overlap
    return out


def build_items(notices: list[NoticeRow], vectors: list[list[float]], chunk_meta: list[dict]) -> list[VectorItem]:
    items = []
    for vec, m in zip(vectors, chunk_meta):
        items.append(VectorItem(id=m["chunk_id"], vector=vec, text=m["text"], metadata=m["meta"]))
    return items


async def main(limit: int) -> None:
    cfg = load_config(ROOT / "config.yaml")
    emb_cfg = next(e for e in cfg["embeddings"] if e["name"] == cfg["default_embedding"])
    embedder = ZhipuEmbeddingModel(**{k: v for k, v in emb_cfg.items() if k != "use"})

    db = NoticeDB(cfg["biao"]["pg_dsn"])
    notices = load_notices(db, limit=limit)
    print(f"载入标讯 {len(notices)} 条（带正文），开始切片+嵌入…")

    chunk_texts: list[str] = []
    chunk_meta: list[dict] = []
    for n in notices:
        chunks = chunk_text(n.full_text)
        for ci, ch in enumerate(chunks):
            text = f"{n.title}\n{ch}" if ci == 0 else ch
            chunk_texts.append(text)
            chunk_meta.append({
                "chunk_id": f"{n.notice_id}#{ci}",
                "text": text,
                "meta": {
                    "notice_id": n.notice_id,
                    "title": n.title,
                    "region_name": n.region_name or "",
                    "industry_type_code": n.industry_type_code or "",
                    "publish_date": n.publish_date or "",
                    "source_site": n.source_site or "",
                    "detail_url": n.detail_url or "",
                },
            })
    print(f"切出 {len(chunk_texts)} 个 chunk，嵌入中（维度待定）…")
    vectors = await embedder.embed(chunk_texts)
    print(f"嵌入完成，dim={embedder.dim}")

    store = NumpyVectorStore()
    store.upsert(build_items(notices, vectors, chunk_meta))
    out = ROOT / cfg["biao"]["vector_store"]
    store.save(str(out))
    print(f"向量库已落盘：{out}  (vectors={len(store)})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="全量入库")
    ap.add_argument("--limit", type=int, default=300)
    args = ap.parse_args()
    asyncio.run(main(0 if args.all else args.limit))
