from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

TOOLS = [
    {
        "name": "p1_close_echo",
        "description": "Return a sanitized beta HTTP MCP echo result.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "message": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "p1_close_write_plan",
        "description": "High-risk write contract sample; production calls require approval.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "change_id": {"type": "string"},
            },
            "required": ["change_id"],
            "additionalProperties": False,
        },
    },
]


class Handler(BaseHTTPRequestHandler):
    server_version = "VangoP1CloseHttpMcp/1.0"

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/") == "/healthz":
            self._send_json({"ok": True, "status": "ok"})
            return
        self.send_error(404)

    def do_POST(self) -> None:  # noqa: N802
        if self.path.rstrip("/") != "/mcp":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("content-length") or "0")
            request = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception:  # noqa: BLE001
            self._send_json(_error(None, -32700, "parse_error"), status=400)
            return

        method = request.get("method")
        request_id = request.get("id")
        if method == "tools/list":
            self._send_json({"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}})
            return
        if method == "tools/call":
            params = request.get("params") or {}
            tool_name = params.get("name")
            if tool_name == "p1_close_echo":
                self._send_json(
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "result": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": "p1-close-http-mcp-beta-ok",
                                }
                            ],
                            "isError": False,
                        },
                    }
                )
                return
            if tool_name == "p1_close_write_plan":
                self._send_json(_error(request_id, -32001, "approval_required"))
                return
            self._send_json(_error(request_id, -32602, "unknown_tool"), status=400)
            return
        self._send_json(_error(request_id, -32601, "method_not_found"), status=400)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, payload: dict[str, Any], *, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the local P1-Close HTTP MCP beta contract server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8765, type=int)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"http-mcp-beta-server listening on http://{args.host}:{args.port}/mcp", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
