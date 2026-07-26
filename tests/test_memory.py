"""用户级记忆：余弦召回 / upsert / 用户隔离 / 删除归属 / remember→召回 / 无记忆跳过。"""
import asyncio
import os
import tempfile

from app.memory.middleware import MemoryMiddleware
from app.memory.remember_tool import RememberTool
from app.persistence.memory_repo import MemoryRepository
from vango_harness.context import Identity, RunContext


def _repo():
    return MemoryRepository(os.path.join(tempfile.mkdtemp(), "mem.db"))


def _ctx(uid="u1"):
    return RunContext(run_id="r", thread_id="t", identity=Identity(user_id=uid), project="biao")


class _FakeEmb:
    async def embed(self, texts):
        return [[1.0 if "陕西" in t else 0.0, 1.0 if "新疆" in t else 0.0, 1.0] for t in texts]


# ---- 仓 ----
def test_search_cosine_ranks_similar_first():
    r = _repo()
    r.add("u1", "biao", "user", "陕西化工", "关注陕西化工标讯", [1.0, 0.0, 0.0])
    r.add("u1", "biao", "user", "新疆煤炭", "关注新疆煤炭", [0.0, 1.0, 0.0])
    hits = r.search("u1", "biao", [0.9, 0.1, 0.0], top_k=2)
    assert hits[0]["name"] == "陕西化工" and hits[0]["score"] > hits[1]["score"]


def test_upsert_by_name():
    r = _repo()
    r.add("u1", "biao", "user", "pref", "旧", [1, 0, 0])
    r.add("u1", "biao", "user", "pref", "新", [0, 1, 0])
    assert r.count("u1", "biao") == 1
    assert r.list_memories("u1", "biao")[0]["content"] == "新"


def test_user_isolation():
    r = _repo()
    r.add("u1", "biao", "user", "a", "u1记忆", [1, 0, 0])
    r.add("u2", "biao", "user", "b", "u2记忆", [1, 0, 0])
    assert r.count("u1", "biao") == 1 and r.count("u2", "biao") == 1
    hits = r.search("u2", "biao", [1, 0, 0], 5)
    assert hits and all(h["content"] == "u2记忆" for h in hits)  # 搜不到别人的


def test_delete_ownership():
    r = _repo()
    r.add("u1", "biao", "user", "a", "x", [1, 0, 0])
    mid = r.list_memories("u1", "biao")[0]["id"]
    assert r.delete("u2", mid) is False and r.count("u1", "biao") == 1  # 别人删不动
    assert r.delete("u1", mid) is True and r.count("u1", "biao") == 0


# ---- 工具 + 中间件 ----
def test_remember_then_recall():
    repo, emb = _repo(), _FakeEmb()
    res = asyncio.run(RememberTool(repo, emb).invoke({"content": "我主要关注陕西化工标讯", "name": "focus"}, _ctx()))
    assert not res.is_error and repo.count("u1", "biao") == 1
    ctx = _ctx()
    ctx.state["current_message"] = "陕西有哪些标讯"
    asyncio.run(MemoryMiddleware(repo, emb).before_agent(ctx, []))
    assert "陕西化工" in ctx.state.get("memory_block", "")


def test_recall_skips_when_empty():
    repo, emb = _repo(), _FakeEmb()
    ctx = _ctx()
    ctx.state["current_message"] = "陕西标讯查询"  # ≥ 门槛，仅测无记忆跳过
    asyncio.run(MemoryMiddleware(repo, emb).before_agent(ctx, []))
    assert "memory_block" not in ctx.state  # 无记忆 → 不注入、不调 embedding


def test_recall_skips_short_query():
    repo, emb = _repo(), _FakeEmb()
    asyncio.run(RememberTool(repo, emb).invoke({"content": "陕西化工偏好", "name": "f"}, _ctx()))
    ctx = _ctx()
    ctx.state["current_message"] = "嗯"  # 太短 → 跳过召回，省 embedding
    asyncio.run(MemoryMiddleware(repo, emb).before_agent(ctx, []))
    assert "memory_block" not in ctx.state


def test_recall_isolated_by_user():
    repo, emb = _repo(), _FakeEmb()
    asyncio.run(RememberTool(repo, emb).invoke({"content": "陕西化工偏好", "name": "f"}, _ctx("u1")))
    ctx = _ctx("u2")  # 另一个用户
    ctx.state["current_message"] = "陕西标讯查询情况"
    asyncio.run(MemoryMiddleware(repo, emb).before_agent(ctx, []))
    assert "memory_block" not in ctx.state  # u2 召回不到 u1 的记忆


def test_search_skips_bad_dim_rows():
    r = _repo()
    r.add("u1", "biao", "user", "good", "好", [1.0, 0.0, 0.0])
    r.add("u1", "biao", "user", "baddim", "坏", [1.0, 0.0])  # 维度 2 ≠ query dim 3
    hits = r.search("u1", "biao", [1.0, 0.0, 0.0], top_k=5)
    assert len(hits) == 1 and hits[0]["name"] == "good"  # 坏维度行被跳过，不崩不连坐


def test_tenant_isolation_allows_same_memory_name():
    r = _repo()
    r.add("u1", "biao", "user", "pref", "tenant-a", [1, 0, 0], tenant_id="tenant-a")
    r.add("u1", "biao", "user", "pref", "tenant-b", [1, 0, 0], tenant_id="tenant-b")

    assert r.count("u1", "biao", tenant_id="tenant-a") == 1
    assert r.count("u1", "biao", tenant_id="tenant-b") == 1
    assert r.list_memories("u1", "biao", tenant_id="tenant-a")[0]["content"] == "tenant-a"
    assert r.list_memories("u1", "biao", tenant_id="tenant-b")[0]["content"] == "tenant-b"

    mid = r.list_memories("u1", "biao", tenant_id="tenant-a")[0]["id"]
    assert r.delete("u1", mid, tenant_id="tenant-b") is False
    assert r.delete("u1", mid, tenant_id="tenant-a") is True
