from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.mcp.live_contract import collect_http_mcp_live_contract
from app.mcp.registry import load_mcp_config


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect a sanitized HTTP/OAuth MCP beta live contract fixture.")
    parser.add_argument("--extensions", default="extensions_config.json")
    parser.add_argument("--server", default="")
    parser.add_argument("--invoke-tool", default="")
    parser.add_argument("--output", default="")
    args = parser.parse_args()

    specs = [item for item in load_mcp_config(ROOT / args.extensions) if item.transport == "http"]
    if args.server:
        specs = [item for item in specs if item.name == args.server]
    if not specs:
        report = {
            "schema_version": "p1-close.http-mcp-live-contract.v1",
            "status": "blocked",
            "ok": False,
            "reason": "http_mcp_beta_server_not_configured",
            "oauth_token_included": False,
            "request_body_included": False,
            "response_body_included": False,
        }
    else:
        report = asyncio.run(collect_http_mcp_live_contract(specs[0], invoke_tool=args.invoke_tool or None))
    text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
