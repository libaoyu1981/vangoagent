"""yudao opaque token 鉴权：introspection → 权限快照 → 短缓存 → Identity。

yudao 的 accessToken 是 opaque UUID（非 JWT），所以必须调 yudao 取权限。
权威端点：yudao 必须新增 `/system/auth/get-agent-permission`，一次返回
  {userId, roles[], permissions[], deptId, dataScope, scopes, regionScope}
（dataScope→regionScope 的业务映射放 yudao 侧，FastAPI 直接消费 regionScope）。
mock 模式：无 yudao 时用本地 token→快照表自测。
"""
from __future__ import annotations

import copy
import logging
import os
import time
from collections.abc import Mapping

import httpx

from app.edition.build import PRODUCT_EDITION
from vango_harness.context import Identity

logger = logging.getLogger(__name__)


class TransientAuthError(Exception):
    """yudao 瞬时不可达（超时/连接错/5xx）——非'token 无效'，不应负缓存、应允许立即重试。"""


# Legacy mock snapshots are test fixtures only.  They are never enabled in the
# Community build and other builds must opt in explicitly.
_ANALYST_PERMISSIONS = [
    "agent:biao:notice:search",
    "agent:biao:notice:stats",
    "agent:biao:notice:report",
    "agent:biao:notice:budget",
    "agent:yanchang:weighbill:read",
    "agent:yanchang:weighbill:write",
    "agent:yanchang:plan:read",
    "agent:yanchang:plan:write",
    "agent:jianyan:analysis:run",
    "agent:jianyan:skill:run",
    "agent:crm:analytics:read",
    "agent:erp:analytics:read",
    "agent:mall:analytics:read",
    "agent:system:datetime:read",
    "agent:system:skill:activate",
    "agent:system:memory:write",
    "agent:system:task:delegate",
]
_VIEWER_PERMISSIONS = [
    "agent:biao:notice:search",
    "agent:biao:notice:report",
    "agent:biao:notice:budget",
    "agent:system:datetime:read",
    "agent:system:skill:activate",
    "agent:system:memory:write",
]

_LEGACY_MOCK_SNAPSHOTS = {
    "tok-alice": {
        "userId": "alice", "roles": ["admin"], "permissions": ["*"],
        "tenantId": "mock-tenant", "deptId": 1, "dataScope": "ALL", "regionScope": "",
    },
    "tok-bob": {
        "userId": "bob", "roles": ["analyst"], "permissions": _ANALYST_PERMISSIONS,
        "tenantId": "mock-tenant", "deptId": 10, "dataScope": "DEPT", "regionScope": "",
    },
    "tok-carol": {
        "userId": "carol", "roles": ["viewer"], "permissions": _VIEWER_PERMISSIONS,
        "tenantId": "mock-tenant", "deptId": 10, "dataScope": "DEPT", "regionScope": "",
    },
    "tok-dora": {
        "userId": "dora", "roles": ["analyst"], "permissions": _ANALYST_PERMISSIONS,
        "tenantId": "mock-tenant", "deptId": 20, "dataScope": "DEPT", "regionScope": "新疆",
    },
}

_COMMUNITY_BOOTSTRAP_TOKEN_ENV = "VANGO_COMMUNITY_BOOTSTRAP_TOKEN"
_COMMUNITY_BOOTSTRAP_TOKEN_MIN_LENGTH = 32
_COMMUNITY_TOKEN_PLACEHOLDERS = frozenset(
    {
        "changeme",
        "change-me",
        "example",
        "password",
        "replace-me",
        "replace-with-your-own-token",
        "secret",
        "token",
        "your-token",
    }
)


def _validate_community_bootstrap_token(value: str | None) -> str:
    """Validate a local Community bootstrap bearer without exposing it.

    This is deliberately a conservative startup check, not an entropy proof.
    It rejects short, repeated, placeholder and legacy ``tok-*`` values while
    still accepting tokens produced by ``secrets.token_urlsafe`` or an
    equivalent password manager.
    """

    token = str(value or "")
    lowered = token.lower()
    if (
        not token
        or token != token.strip()
        or len(token) < _COMMUNITY_BOOTSTRAP_TOKEN_MIN_LENGTH
        or any(char.isspace() for char in token)
        or lowered.startswith("tok-")
        or lowered in _COMMUNITY_TOKEN_PLACEHOLDERS
        or any(placeholder in lowered for placeholder in _COMMUNITY_TOKEN_PLACEHOLDERS)
        or len(set(token)) < 10
    ):
        raise ValueError(
            "community mock auth requires a high-entropy "
            f"{_COMMUNITY_BOOTSTRAP_TOKEN_ENV}; generate one locally with "
            "Python secrets.token_urlsafe(48)"
        )
    return token


def _community_bootstrap_snapshot() -> dict:
    return {
        "userId": "community-bootstrap-admin",
        "roles": ["admin"],
        "permissions": ["*"],
        "tenantId": "community-local",
        "deptId": 1,
        "dataScope": "ALL",
        "regionScope": "",
    }


class YudaoAuth:
    def __init__(
        self,
        base_url: str,
        mode: str = "mock",
        cache_ttl: int = 60,
        agent_permission_path: str = "/system/auth/get-agent-permission",
        tenant_id: str | int | None = None,
        *,
        mock_snapshots: Mapping[str, Mapping] | None = None,
        allow_legacy_mock_snapshots: bool = False,
        community_bootstrap_token: str | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.mode = str(mode).strip().lower()
        self.ttl = cache_ttl
        self.path = agent_permission_path
        self.tenant_id = tenant_id
        self._cache: dict[str, tuple[float, Identity | None]] = {}  # token -> (expire_ts, Identity|None负缓存)
        self._mock_snapshots = self._build_mock_snapshots(
            mock_snapshots=mock_snapshots,
            allow_legacy=allow_legacy_mock_snapshots,
            community_bootstrap_token=community_bootstrap_token,
        )

    def _build_mock_snapshots(
        self,
        *,
        mock_snapshots: Mapping[str, Mapping] | None,
        allow_legacy: bool,
        community_bootstrap_token: str | None,
    ) -> dict[str, dict]:
        if self.mode != "mock":
            return {}

        supplied = {
            str(token): copy.deepcopy(dict(snapshot))
            for token, snapshot in (mock_snapshots or {}).items()
        }
        if PRODUCT_EDITION == "community":
            if allow_legacy:
                raise ValueError(
                    "community build forbids legacy fixed mock tokens"
                )
            token = _validate_community_bootstrap_token(
                community_bootstrap_token
                if community_bootstrap_token is not None
                else os.environ.get(_COMMUNITY_BOOTSTRAP_TOKEN_ENV)
            )
            unexpected = set(supplied) - {token}
            if unexpected:
                raise ValueError(
                    "community mock snapshots may only bind the configured bootstrap token"
                )
            snapshot = supplied.get(token) or _community_bootstrap_snapshot()
            if not snapshot.get("userId"):
                raise ValueError("community bootstrap snapshot requires userId")
            return {token: snapshot}

        if allow_legacy:
            for token, snapshot in _LEGACY_MOCK_SNAPSHOTS.items():
                supplied.setdefault(token, copy.deepcopy(snapshot))
        return supplied

    def _headers(self, token: str) -> dict:
        h = {"Authorization": f"Bearer {token}"}
        if self.tenant_id not in (None, ""):
            h["tenant-id"] = str(self.tenant_id)  # yudao 多租户：部分端点需带
        return h

    async def _fetch(self, token: str) -> dict | None:
        if self.mode == "mock":
            return self._mock_snapshots.get(token)
        headers = self._headers(token)
        transient = False  # 区分'yudao 明确判定无效' 与 'yudao 瞬时不可达'
        # 仅记录端点判定结果（状态码/失败类型），不含响应正文、token、PII —— 用于排查 401 归因。
        custom_status: int | str = "n/a"
        fallback_status: int | str = "n/a"
        async with httpx.AsyncClient(timeout=8.0) as c:
            # 1) 优先 yudao 定制端点（roles+permissions+deptId+dataScope+scopes 一次取全）
            try:
                r = await c.get(f"{self.base_url}{self.path}", headers=headers)
                custom_status = r.status_code
                if r.status_code >= 500:
                    transient = True
                elif r.status_code == 200:
                    b = r.json()
                    if isinstance(b, dict) and b.get("code") == 0 and b.get("data"):
                        return b["data"]
                    custom_status = f"200/code={b.get('code') if isinstance(b, dict) else '?'}"
            except httpx.TransportError as exc:  # 超时/连接错（TimeoutException 亦其子类）
                custom_status = f"transport:{type(exc).__name__}"
                transient = True
            except Exception as exc:
                custom_status = f"error:{type(exc).__name__}"
            # 2) 兜底：现成 get-permission-info（本身即校验 token；老版本只给 roles+deptId）
            try:
                r = await c.get(f"{self.base_url}/system/auth/get-permission-info", headers=headers)
                fallback_status = r.status_code
                if r.status_code >= 500:
                    transient = True
                elif r.status_code == 200:
                    b = r.json()
                    if isinstance(b, dict) and b.get("code") == 0 and b.get("data"):
                        d = b["data"]
                        user = d.get("user") or {}
                        return {"userId": user.get("id"), "roles": list(d.get("roles") or []),
                                "permissions": list(d.get("permissions") or []),
                                "deptId": user.get("deptId"), "dataScope": "", "regionScope": ""}
                    fallback_status = f"200/code={b.get('code') if isinstance(b, dict) else '?'}"
            except httpx.TransportError as exc:
                fallback_status = f"transport:{type(exc).__name__}"
                transient = True
            except Exception as exc:
                fallback_status = f"error:{type(exc).__name__}"
        if transient:  # 瞬时故障：上抛，让 resolve 不负缓存
            logger.info(
                "yudao introspection transient failure: custom=%s fallback=%s tenant=%r",
                custom_status, fallback_status, self.tenant_id,
            )
            raise TransientAuthError()
        # 明确无效（401/code!=0/端点不存在）：原实现在此静默返回 None → 401，无任何线索。
        # 记录两端点状态码便于归因（不含响应正文/token/PII）。
        logger.warning(
            "yudao introspection rejected token: custom=%s fallback=%s tenant=%r base=%s",
            custom_status, fallback_status, self.tenant_id, self.base_url,
        )
        return None

    @staticmethod
    def _to_identity(snap: dict) -> Identity:
        attrs: dict = {"dept_id": snap.get("deptId"), "data_scope": snap.get("dataScope")}
        tenant_id = snap.get("tenantId") or snap.get("tenant_id") or snap.get("tenant-id")
        if tenant_id not in (None, ""):
            attrs["tenant_id"] = str(tenant_id)
            attrs["tenant_source"] = "yudao"
        org_id = snap.get("orgId") or snap.get("org_id")
        if org_id not in (None, ""):
            attrs["org_id"] = str(org_id)
        version = snap.get("dataScopeVersion") or snap.get("permissionVersion") or snap.get("updatedAt")
        if version not in (None, ""):
            attrs["data_scope_version"] = str(version)
        if snap.get("scopes") is not None:
            attrs["scopes"] = snap.get("scopes") or {}
        region = snap.get("regionScope") or ""
        if region:
            attrs["region_scope"] = region  # → 工具内 RLS 强制
        uid = str(snap.get("userId") or "unknown")
        return Identity(
            user_id=uid,
            channel_user_id=uid,
            roles=snap.get("roles") or [],
            permissions=snap.get("permissions") or [],
            attrs=attrs,
        )

    _MAX_CACHE = 2000   # 缓存上限，防内存泄漏
    _NEG_TTL = 10       # 失败结果短缓存秒数：挡住坏 token 反复打 introspection

    async def resolve(self, token: str | None) -> Identity | None:
        if not token:
            return None
        now = time.time()
        hit = self._cache.get(token)
        if hit and hit[0] > now:
            return hit[1]  # 可能是 Identity 或 None（负缓存）
        try:
            snap = await self._fetch(token)
        except TransientAuthError:
            return None  # yudao 瞬时故障：本次拒绝但【不负缓存】，下次请求立即重试穿透（不钉死合法 token）
        ident = self._to_identity(snap) if snap else None
        self._cache[token] = (now + (self.ttl if ident else self._NEG_TTL), ident)
        self._evict(now)
        return ident

    def _evict(self, now: float) -> None:
        for k in [k for k, (exp, _) in self._cache.items() if exp <= now]:  # 先清过期
            del self._cache[k]
        if len(self._cache) > self._MAX_CACHE:  # 仍超上限 → 按到期时间淘汰最早的
            extra = len(self._cache) - self._MAX_CACHE
            for k, _ in sorted(self._cache.items(), key=lambda kv: kv[1][0])[:extra]:
                del self._cache[k]
