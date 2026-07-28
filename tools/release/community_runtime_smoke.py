#!/usr/bin/env python3
"""Run the public Community runtime startup/auth/status smoke contract."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


HOST = "127.0.0.1"
PORT = 18081
BASE_URL = f"http://{HOST}:{PORT}"
_HTTP = build_opener(ProxyHandler({}))


def request(path: str, *, token: str | None = None) -> tuple[int, object]:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        with _HTTP.open(Request(BASE_URL + path, headers=headers), timeout=3) as response:
            body = response.read().decode("utf-8")
            return response.status, json.loads(body) if body else {}
    except HTTPError as error:
        body = error.read().decode("utf-8")
        return error.code, json.loads(body) if body else {}


def wait_ready(process: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("community runtime exited before becoming ready")
        try:
            status, _ = request("/health")
        except (URLError, TimeoutError):
            time.sleep(0.25)
            continue
        if status == 200:
            return
        time.sleep(0.25)
    raise RuntimeError("community runtime did not become healthy within 45 seconds")


def main() -> int:
    env = dict(os.environ)
    token = env.get("VANGO_COMMUNITY_BOOTSTRAP_TOKEN") or secrets.token_urlsafe(48)
    env["VANGO_COMMUNITY_BOOTSTRAP_TOKEN"] = token
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.gateway.main:app",
            "--host",
            HOST,
            "--port",
            str(PORT),
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        wait_ready(process)
        for path in ("/ready", "/v1/license/status", "/v1/edition/status"):
            status, _ = request(path)
            if status != 200:
                raise RuntimeError(f"runtime smoke expected 200 for {path}, received {status}")
        status, _ = request("/v1/conversations?profile_key=crm")
        if status != 401:
            raise RuntimeError(
                f"runtime smoke expected bootstrap auth rejection, received {status}"
            )
        status, payload = request("/v1/conversations?profile_key=crm", token=token)
        if status != 200 or not isinstance(payload, dict) or "data" not in payload:
            raise RuntimeError("runtime smoke failed authenticated conversation bootstrap")
        print("community runtime smoke passed")
        return 0
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
if __name__ == "__main__":
    raise SystemExit(main())
