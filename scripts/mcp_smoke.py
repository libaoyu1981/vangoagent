"""MCP 往返验证：bridge 经 stdio 连 biao MCP server，列工具、调工具、验 RLS 注入。

uv run python scripts/mcp_smoke.py
"""
from __future__ import annotations

import asyncio
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from vango_harness.context import Identity, RunContext
from vango_harness.tools.mcp_bridge import MCPBridge


def ctx_for(user: str, scope: str | None = None) -> RunContext:
    return RunContext(run_id="x", thread_id="x",
                      identity=Identity(user_id=user, attrs=({"region_scope": scope} if scope else {})))


async def main():
    servers = json.loads((ROOT / "extensions_config.json").read_text(encoding="utf-8"))["servers"]
    bridge = MCPBridge(servers, cwd=str(ROOT))

    print("=== discover（经 stdio 连 MCP server，列工具）===")
    proxies = await bridge.discover()
    by_name = {p.name: p for p in proxies}
    for p in proxies:
        print(f"  - {p.name}: {p.description[:40]}…  (schema keys={list(p.parameters.get('properties', {}).keys())})")

    print("\n=== 调 notice_stats（经 MCP，bob 无数据域）===")
    r = await by_name["notice_stats"].invoke({"group_by": ["source_site"], "limit": 3}, ctx_for("bob"))
    print("  content:", r.content.replace("\n", " ")[:90])
    print("  meta.sql:", r.meta.get("sql"))

    print("\n=== RLS 经 MCP：dora(域=新疆) 恶意填 region=北京 ===")
    rd = await by_name["notice_stats"].invoke({"region": "北京"}, ctx_for("dora", "新疆"))
    print("  dora meta.params:", rd.meta.get("params"), "->", rd.content)
    rb = await by_name["notice_stats"].invoke({"region": "北京"}, ctx_for("bob"))
    print("  bob  meta.params:", rb.meta.get("params"), "->", rb.content)

    if "notice_report" in by_name:
        print("\n=== 调 notice_report（经 MCP）===")
        rr = await by_name["notice_report"].invoke({"region": "陕西", "top_n": 2}, ctx_for("bob"))
        print("  报告前180字:", rr.content[:180].replace("\n", " "))

    if "notice_search" in by_name:
        print("\n=== 调 notice_search（经 MCP）===")
        rs = await by_name["notice_search"].invoke({"query": "化工 维保", "top_k": 2}, ctx_for("bob"))
        print("  来源数:", len(rs.meta.get("sources", [])), "| 首条:", (rs.meta.get("sources") or [{}])[0].get("title"))


if __name__ == "__main__":
    asyncio.run(main())
