"""全量入库到 pgvector（流式：批量取数→切片→嵌入→upsert，内存有界、可断点续传）。

前置：PG 已装 vector 扩展（见 docs/pgvector-setup.md）。用法：
  uv run python -m app.projects.biao.ingest_pg --all            # 全量（1-2 小时后台）
  uv run python -m app.projects.biao.ingest_pg --limit 3000     # 先来一批验证
可中断重跑（on conflict do nothing 续传）。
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
from vango_harness.vectorstore.pgvector_store import PgVectorStore  # noqa: E402
from app.projects.biao.ingest import chunk_text  # noqa: E402  复用切片
from app.projects.biao.notice_db import NoticeDB  # noqa: E402
from app.projects.biao.notice_source import load_notices  # noqa: E402

NOTICE_BATCH = 60  # 每批处理的标讯数（控制内存与单次嵌入量）


async def main(limit: int) -> None:
    cfg = load_config(ROOT / "config.yaml")
    emb_cfg = next(e for e in cfg["embeddings"] if e["name"] == cfg["default_embedding"])
    embedder = ZhipuEmbeddingModel(**{k: v for k, v in emb_cfg.items() if k != "use"})
    store = PgVectorStore(cfg["biao"]["pg_dsn"], dim=cfg["biao"].get("vector_dim", 2048))
    store.ensure_schema()  # CREATE EXTENSION vector + 表 + HNSW；未装扩展会在此明确报错

    notices = load_notices(NoticeDB(cfg["biao"]["pg_dsn"]), limit=limit)
    print(f"待入库标讯 {len(notices)} 条；分批嵌入+upsert（批 {NOTICE_BATCH} 条）…")
    done = 0
    for s in range(0, len(notices), NOTICE_BATCH):
        batch = notices[s:s + NOTICE_BATCH]
        texts, items_meta = [], []
        for n in batch:
            for ci, ch in enumerate(chunk_text(n.full_text)):
                text = f"{n.title}\n{ch}" if ci == 0 else ch
                texts.append(text)
                items_meta.append((f"{n.notice_id}#{ci}", text, {
                    "notice_id": n.notice_id, "title": n.title, "region_name": n.region_name or "",
                    "industry_type_code": n.industry_type_code or "", "publish_date": n.publish_date or "",
                    "source_site": n.source_site or "", "detail_url": n.detail_url or "",
                }))
        vecs = await embedder.embed(texts)
        store.upsert([VectorItem(id=m[0], vector=v, text=m[1], metadata=m[2]) for v, m in zip(vecs, items_meta)])
        done += len(batch)
        print(f"  已入库 {done}/{len(notices)} 标讯（{len(texts)} chunk/批，dim={embedder.dim}）", flush=True)
    print(f"完成。向量库当前条数：{store.count()}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--limit", type=int, default=2000)
    args = ap.parse_args()
    asyncio.run(main(0 if args.all else args.limit))
