from __future__ import annotations

import asyncio

from app.projects.biao.notice_search_tool import NoticeSearchTool
from app.rag import build_acl_scope
from vango_harness.context import Identity, RunContext
from vango_harness.vectorstore.base import VectorItem
from vango_harness.vectorstore.numpy_store import NumpyVectorStore


class _Emb:
    name = "fake"
    dim = 2

    async def embed(self, texts):
        return [[1.0, 0.0] for _ in texts]


def _ctx(tenant_id: str, attrs=None):
    return RunContext(
        run_id="r",
        thread_id="t",
        tenant_id=tenant_id,
        identity=Identity(user_id="u", attrs=attrs or {"data_scope": "ALL"}),
        project="biao",
    )


def _store():
    store = NumpyVectorStore()
    store.upsert(
        [
            VectorItem(
                id="n1#0",
                vector=[1.0, 0.0],
                text="tenant scoped notice evidence",
                metadata={"notice_id": "n1", "region_name": "Xinjiang", "title": "notice", "detail_url": "https://example.test/n1"},
            )
        ]
    )
    return store


def test_p0a_rag_acl_scope_carries_tenant_project_user_and_version():
    ctx = _ctx("tenant-a", {"data_scope": "ALL", "data_scope_version": "v1"})

    acl = build_acl_scope(ctx, allowed=True, project="biao", region="Xinjiang")

    assert acl.tenant_id == "tenant-a"
    assert acl.project == "biao"
    assert acl.user_id == "u"
    assert acl.data_scope_version == "v1"


def test_p0a_rag_acl_denial_returns_no_sources_and_must_be_rerun_after_ragflow_p0c():
    tool = NoticeSearchTool(_Emb(), _store(), min_score=0.0)

    res = asyncio.run(tool.invoke({"query": "notice"}, _ctx("tenant-a", {"data_scope": "DEPT"})))

    assert res.is_error is True
    assert res.meta["rls_denied"] is True
    assert res.meta["sources"] == []
    assert res.meta["no_answer_reason"] == "rls_denied"
