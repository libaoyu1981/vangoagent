"""yudao 真联调验证器。base_url/tenant 取自 config.yaml 的 yudao 段。

用法：
  python scripts/yudao_probe.py                         # 连通性/信封检查（dummy token，无需凭据）
  python scripts/yudao_probe.py --token <yudao_token>   # 用真 token 走 YudaoAuth(real) 取身份
  python scripts/yudao_probe.py --login <user> <pass>   # 登录拿 token 再取身份（完整 e2e）
"""
from __future__ import annotations

import argparse
import asyncio
import io
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from vango_harness.config import load_config
from app.gateway.auth.yudao import YudaoAuth


async def connectivity(base: str, tenant) -> None:
    h = {"Authorization": "Bearer dummy", "tenant-id": str(tenant)}
    async with httpx.AsyncClient(timeout=8.0) as c:
        for ep, m in [("/system/oauth2/check-token?token=dummy", "post"), ("/system/auth/get-permission-info", "get")]:
            try:
                r = await (c.post if m == "post" else c.get)(f"{base}{ep}", headers=h)
                print(f"  {m.upper()} {ep}\n     HTTP {r.status_code} | {r.text[:180]}")
            except Exception as e:
                print(f"  {m.upper()} {ep} -> ERR {e}")


async def login(base: str, tenant, user: str, pwd: str) -> str | None:
    async with httpx.AsyncClient(timeout=8.0) as c:
        r = await c.post(f"{base}/system/auth/login", headers={"tenant-id": str(tenant)},
                         json={"username": user, "password": pwd})
    b = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    print(f"  login HTTP {r.status_code} code={b.get('code')} msg={b.get('msg')}")
    return (b.get("data") or {}).get("accessToken")


async def main(args) -> None:
    cfg = load_config(ROOT / "config.yaml")
    base = cfg["yudao"]["base_url"]
    tenant = cfg["yudao"].get("tenant_id")
    auth = YudaoAuth(base_url=base, mode="real", tenant_id=tenant,
                     agent_permission_path=cfg["yudao"].get("agent_permission_path", "/system/auth/get-agent-permission"))
    print(f"yudao base={base} tenant={tenant}")
    if args.login:
        tok = await login(base, tenant, args.login[0], args.login[1])
        if not tok:
            print("  登录失败，拿不到 token"); return
        print(f"  token={tok[:12]}…")
        print("  YudaoAuth.resolve →", await auth.resolve(tok))
    elif args.token:
        print("  YudaoAuth.resolve →", await auth.resolve(args.token))
    else:
        print("=== 连通性 / 信封检查（dummy token）===")
        await connectivity(base, tenant)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--token")
    ap.add_argument("--login", nargs=2, metavar=("USER", "PASS"))
    args = ap.parse_args()
    asyncio.run(main(args))
