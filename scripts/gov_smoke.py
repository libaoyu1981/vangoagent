"""治理层验证：Casbin RBAC + 数据域(RLS) + 审计落库。复用网关真实接线。

uv run python scripts/gov_smoke.py
"""
from __future__ import annotations

import asyncio
import io
import sqlite3
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from app.gateway import main as gw  # noqa: E402  触发真实接线
from vango_harness.context import RunContext  # noqa: E402
from vango_harness.messages import Message, Role  # noqa: E402


async def ask(user: str, q: str):
    loop = gw.build_loop()
    ctx = RunContext(run_id=str(uuid.uuid4()), thread_id=f"{user}-thr", identity=gw.resolve_identity(user), project="biao")
    calls, final = [], ""
    pending = None
    async for ev in loop.run(ctx, [Message(role=Role.USER, content=q)]):
        if ev.type == "tool_start":
            pending = ev.data
        elif ev.type == "tool_end":
            calls.append({"name": ev.data.get("name"), "args": (pending or {}).get("args"), "sql": ev.data.get("sql")})
        elif ev.type == "final":
            final = ev.data.get("content", "")
    return ctx.state.get("allowed_tools"), calls, final


async def ask_thread(user: str, thread: str, q: str):
    """同一线程多轮，用于演示审计哈希链。"""
    loop = gw.build_loop()
    ctx = RunContext(run_id=str(uuid.uuid4()), thread_id=thread, identity=gw.resolve_identity(user), project="biao")
    final = ""
    async for ev in loop.run(ctx, [Message(role=Role.USER, content=q)]):
        if ev.type == "final":
            final = ev.data.get("content", "")
    return final


async def main():
    # 清空审计表，干净演示
    con = sqlite3.connect(gw.CFG["security"]["audit_db"]); con.execute("delete from audit"); con.commit(); con.close()

    print("=== 1) Casbin 直查（user × tool）===")
    for u in ["alice", "bob", "carol", "dora"]:
        s = gw._ENFORCER.enforce(u, "biao", "tool:notice_stats", "use")
        k = gw._ENFORCER.enforce(u, "biao", "tool:notice_search", "use")
        print(f"  {u:6} notice_stats={s}  notice_search={k}")

    print("\n=== 2) bob(analyst) 问数：应能调 notice_stats ===")
    allowed, calls, final = await ask("bob", "各来源平台标讯数量排名前5")
    print("  allowed_tools:", allowed)
    print("  tool_calls:", [(c["name"], c["sql"]) for c in calls])

    print("\n=== 3) carol(viewer) 问数：notice_stats 应被 RBAC 过滤掉 ===")
    allowed, calls, final = await ask("carol", "各来源平台标讯数量排名前5")
    print("  allowed_tools:", allowed)
    print("  调用过 notice_stats 吗:", any(c["name"] == "notice_stats" for c in calls))
    print("  最终回答(前120):", final[:120])

    print("\n=== 4) RLS 确定性证明：dora(数据域=新疆) 即便恶意填 region=北京，也被强制为新疆 ===")
    tool = gw._REGISTRY.get("notice_stats")
    ctx_dora = RunContext(run_id="x", thread_id="x", identity=gw.resolve_identity("dora"), project="biao")
    ctx_bob = RunContext(run_id="x", thread_id="x", identity=gw.resolve_identity("bob"), project="biao")
    r_dora = await tool.invoke({"region": "北京"}, ctx_dora)   # 恶意：明明域是新疆却问北京
    r_bob = await tool.invoke({"region": "北京"}, ctx_bob)     # 无域：正常问北京
    print(f"  dora 参数={r_dora.meta['params']}  → {r_dora.content}")
    print(f"  bob  参数={r_bob.meta['params']}  → {r_bob.content}")
    print("  结论：dora 的 SQL 参数被强制为 %新疆%，模型/请求都无法把数据域改成北京。")

    print("\n=== 5) 审计哈希链：同一线程两轮，prev_hash 应链上一轮 ===")
    await ask_thread("bob", "chain-demo", "总共有多少条标讯")
    await ask_thread("bob", "chain-demo", "其中招标公告有多少条")

    print("\n=== 6) 审计库 ===")
    con = sqlite3.connect(gw.CFG["security"]["audit_db"])
    n = con.execute("select count(*) from audit").fetchone()[0]
    print(f"  audit 行数: {n}")
    import json as _j
    for r in con.execute("select id, user, thread_id, substr(hash,1,12), substr(prev_hash,1,12), tool_trace from audit order by id"):
        tt = _j.loads(r[5] or "[]")
        sqls = [t.get("sql") for t in tt if t.get("sql")]
        print(f"  #{r[0]} user={r[1]:6} thread={r[2]:12} hash={r[3]} prev={r[4] or '(创世)':12} sql溯源={sqls}")
    con.close()


if __name__ == "__main__":
    asyncio.run(main())
