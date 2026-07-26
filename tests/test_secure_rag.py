import asyncio
import json
from pathlib import Path

from app.projects.biao.notice_search_tool import NoticeSearchTool
from vango_harness.context import Identity, RunContext
from vango_harness.messages import Message, Role
from vango_harness.middleware.context_inject import ContextInjectMiddleware
from vango_harness.models.base import ModelRequest
from vango_harness.vectorstore.base import VectorItem
from vango_harness.vectorstore.numpy_store import NumpyVectorStore


class _Emb:
    name = "fake"
    dim = 2

    async def embed(self, texts):
        return [[1.0, 0.0] for _ in texts]


def _store():
    store = NumpyVectorStore()
    store.upsert(
        [
            VectorItem(
                id="n1#0",
                vector=[1.0, 0.0],
                text="陕西 电梯 维保 招标 公告 采购 内容",
                metadata={
                    "detail_url": "https://example.test/n1",
                    "industry_type_code": "C",
                    "notice_id": "n1",
                    "publish_date": "2026-06-01",
                    "region_name": "陕西",
                    "source_site": "demo",
                    "title": "陕西电梯维保招标公告",
                },
            )
        ]
    )
    return store


def _ctx(attrs=None):
    return RunContext(
        run_id="r",
        thread_id="t",
        identity=Identity(user_id="u1", attrs=attrs or {"data_scope": "ALL"}),
        project="biao",
    )


def test_notice_search_returns_sources_and_rag_trace():
    tool = NoticeSearchTool(_Emb(), _store(), min_score=0.0)

    res = asyncio.run(tool.invoke({"query": "电梯维保", "top_k": 1}, _ctx()))

    assert res.is_error is False
    assert res.meta["sources"][0]["title"] == "陕西电梯维保招标公告"
    assert res.meta["rag_trace"]["returned_count"] == 1
    assert res.meta["rag_trace"]["source_ids"] == ["n1"]
    assert "检索到以下标讯" in res.content


def test_notice_search_no_candidates_returns_structured_no_answer():
    tool = NoticeSearchTool(_Emb(), _store(), min_score=0.0)

    res = asyncio.run(tool.invoke({"query": "火星基地招标", "region": "火星"}, _ctx()))

    assert res.is_error is False
    assert res.meta["no_answer"] is True
    assert res.meta["no_answer_reason"] == "no_candidates"
    assert res.meta["rag_trace"]["candidate_count"] == 0
    assert res.meta["sources"] == []
    assert "没有足够依据" in res.content


def test_notice_search_low_confidence_returns_no_answer():
    tool = NoticeSearchTool(_Emb(), _store(), min_score=1.0)

    res = asyncio.run(tool.invoke({"query": "电梯维保"}, _ctx()))

    assert res.is_error is False
    assert res.meta["no_answer"] is True
    assert res.meta["no_answer_reason"] == "low_confidence"
    assert res.meta["rag_trace"]["threshold"] == 1.0
    assert res.meta["rag_trace"]["top_score"] is not None


def test_notice_search_rls_denied_is_structured_no_answer():
    tool = NoticeSearchTool(_Emb(), _store(), min_score=0.0)

    res = asyncio.run(tool.invoke({"query": "电梯维保"}, _ctx({"data_scope": "DEPT"})))

    assert res.is_error is True
    assert res.meta["rls_denied"] is True
    assert res.meta["no_answer"] is True
    assert res.meta["no_answer_reason"] == "rls_denied"
    assert res.meta["sources"] == []


def test_context_inject_adds_untrusted_content_policy():
    req = ModelRequest(model="m", messages=[Message(role=Role.USER, content="q")])
    mw = ContextInjectMiddleware("BASE")

    asyncio.run(mw.before_model(_ctx(), req))

    assert req.messages[0].role == Role.SYSTEM
    assert "untrusted_content" in (req.messages[0].content or "")
    assert "no_answer=true" in (req.messages[0].content or "")


def test_secure_rag_eval_dataset_is_well_formed():
    path = Path("evals/rag/secure_rag_minimum.jsonl")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    assert {r["case_type"] for r in rows} == {
        "leakage",
        "low_confidence",
        "no_answer",
        "permission_boundary",
    }
    assert len({r["id"] for r in rows}) == len(rows)
    assert all(r["project"] == "biao" and r["question"] and r["expected"] for r in rows)
