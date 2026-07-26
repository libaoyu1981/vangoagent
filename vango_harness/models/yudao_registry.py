"""Load model/API-key control-plane data from yudao Admin API.

The loader returns ordinary vango_harness model config dictionaries, so the
runtime keeps using the existing Python model classes. yudao is the control
plane; vango_harness remains the execution plane.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx


YUDAO_STATUS_ENABLED = 0
YUDAO_MODEL_TYPE_CHAT = 1
YUDAO_MODEL_TYPE_EMBEDDING = 5

OPENAI_COMPAT_CHAT = "vango_harness.models.openai_compat:OpenAICompatModel"
ZHIPU_EMBEDDING = "vango_harness.embeddings.zhipu:ZhipuEmbeddingModel"

DEFAULT_CHAT_ADAPTERS: dict[str, dict[str, Any]] = {
    "OpenAI": {"use": OPENAI_COMPAT_CHAT},
    "DeepSeek": {"use": OPENAI_COMPAT_CHAT, "base_url": "https://api.deepseek.com/v1"},
    "ZhiPu": {"use": OPENAI_COMPAT_CHAT, "base_url": "https://open.bigmodel.cn/api/paas/v4"},
    "TongYi": {"use": OPENAI_COMPAT_CHAT, "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1"},
    "SiliconFlow": {"use": OPENAI_COMPAT_CHAT, "base_url": "https://api.siliconflow.cn/v1"},
    "Moonshot": {"use": OPENAI_COMPAT_CHAT, "base_url": "https://api.moonshot.cn/v1"},
    "DouBao": {"use": OPENAI_COMPAT_CHAT, "base_url": "https://ark.cn-beijing.volces.com/api/v3"},
}

DEFAULT_EMBEDDING_ADAPTERS: dict[str, dict[str, Any]] = {
    "OpenAI": {"use": ZHIPU_EMBEDDING, "base_url": "https://api.openai.com/v1"},
    "ZhiPu": {"use": ZHIPU_EMBEDDING, "base_url": "https://open.bigmodel.cn/api/paas/v4"},
    "TongYi": {"use": ZHIPU_EMBEDDING, "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1"},
    "SiliconFlow": {"use": ZHIPU_EMBEDDING, "base_url": "https://api.siliconflow.cn/v1"},
}


@dataclass
class YudaoRegistryStatus:
    enabled: bool = False
    source: str = "config"
    loaded_models: int = 0
    loaded_embeddings: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    error: str | None = None

    def skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "source": self.source,
            "loaded_models": self.loaded_models,
            "loaded_embeddings": self.loaded_embeddings,
            "skipped": dict(self.skipped),
            "error": self.error,
        }


def _merge_adapters(defaults: dict[str, dict[str, Any]], overrides: dict | None) -> dict[str, dict[str, Any]]:
    merged = {k: dict(v) for k, v in defaults.items()}
    for platform, value in (overrides or {}).items():
        if value is None or value is False:
            merged.pop(platform, None)
        elif isinstance(value, dict):
            base = merged.get(platform, {})
            merged[platform] = {**base, **value}
    return merged


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _unique_name(base: str, used: set[str], row_id: Any) -> str:
    name = _clean(base) or f"yudao-model-{row_id}"
    if name not in used:
        used.add(name)
        return name
    alt = f"{name}#{row_id}"
    used.add(alt)
    return alt


def _base_url(row_url: Any, adapter: dict[str, Any]) -> str:
    return (_clean(row_url) or _clean(adapter.get("base_url"))).rstrip("/")


def build_yudao_model_configs(
    models: list[dict[str, Any]],
    api_keys: list[dict[str, Any]],
    *,
    chat_adapters: dict[str, dict[str, Any]] | None = None,
    embedding_adapters: dict[str, dict[str, Any]] | None = None,
    used_names: set[str] | None = None,
    status: YudaoRegistryStatus | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], YudaoRegistryStatus]:
    """Convert yudao AI rows into vango_harness config rows.

    Secrets are kept only in the returned config rows; status contains counts
    and skip reasons, never API key values.
    """
    status = status or YudaoRegistryStatus(enabled=True, source="yudao_api")
    used_names = used_names or set()
    chat_adapters = chat_adapters or DEFAULT_CHAT_ADAPTERS
    embedding_adapters = embedding_adapters or DEFAULT_EMBEDDING_ADAPTERS
    key_by_id = {k.get("id"): k for k in api_keys}
    out_models: list[dict[str, Any]] = []
    out_embeddings: list[dict[str, Any]] = []

    for row in sorted(models, key=lambda r: (r.get("type") or 0, r.get("sort") or 0, r.get("id") or 0)):
        if row.get("status") != YUDAO_STATUS_ENABLED:
            status.skip("model_disabled")
            continue
        key = key_by_id.get(row.get("keyId"))
        if not key:
            status.skip("missing_api_key")
            continue
        if key.get("status") != YUDAO_STATUS_ENABLED:
            status.skip("api_key_disabled")
            continue
        api_key = _clean(key.get("apiKey"))
        if not api_key:
            status.skip("api_key_empty")
            continue

        platform = _clean(row.get("platform") or key.get("platform"))
        model_type = row.get("type")
        adapter = None
        target = None
        if model_type == YUDAO_MODEL_TYPE_CHAT:
            adapter = chat_adapters.get(platform)
            target = out_models
        elif model_type == YUDAO_MODEL_TYPE_EMBEDDING:
            adapter = embedding_adapters.get(platform)
            target = out_embeddings
        else:
            status.skip("unsupported_model_type")
            continue
        if not adapter:
            status.skip(f"unsupported_platform:{platform or 'unknown'}")
            continue

        base_url = _base_url(key.get("url"), adapter)
        if not base_url:
            status.skip("missing_base_url")
            continue

        cfg = {
            "name": _unique_name(row.get("model") or row.get("name"), used_names, row.get("id")),
            "use": adapter["use"],
            "base_url": base_url,
            "model": _clean(row.get("model")),
            "api_key": api_key,
            "source": "yudao",
            "yudao_model_id": row.get("id"),
            "yudao_api_key_id": key.get("id"),
            "platform": platform,
        }
        if row.get("temperature") is not None:
            cfg["temperature"] = row.get("temperature")
        if row.get("maxTokens") is not None:
            cfg["max_tokens"] = row.get("maxTokens")
        for k, v in adapter.items():
            if k not in cfg and k not in ("base_url", "use"):
                cfg[k] = v
        target.append(cfg)

    status.loaded_models = len(out_models)
    status.loaded_embeddings = len(out_embeddings)
    return out_models, out_embeddings, status


class YudaoApiRegistryClient:
    def __init__(
        self,
        *,
        base_url: str,
        username: str,
        password: str,
        tenant_id: str | int | None = None,
        timeout: float = 10.0,
        page_size: int = 200,
    ):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.tenant_id = tenant_id
        self.timeout = timeout
        self.page_size = page_size

    def _headers(self, token: str | None = None) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.tenant_id not in (None, ""):
            headers["tenant-id"] = str(self.tenant_id)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _login(self, client: httpx.Client) -> str:
        resp = client.post(
            f"{self.base_url}/system/auth/login",
            json={"username": self.username, "password": self.password},
            headers=self._headers(),
        )
        resp.raise_for_status()
        body = resp.json()
        token = ((body.get("data") or {}).get("accessToken")) if body.get("code") == 0 else None
        if not token:
            raise RuntimeError(f"yudao login failed: code={body.get('code')} msg={body.get('msg')}")
        return token

    def _page(self, client: httpx.Client, token: str, path: str) -> list[dict[str, Any]]:
        page_no, rows = 1, []
        while True:
            resp = client.get(
                f"{self.base_url}{path}",
                params={"pageNo": page_no, "pageSize": self.page_size},
                headers=self._headers(token),
            )
            resp.raise_for_status()
            body = resp.json()
            if body.get("code") != 0:
                raise RuntimeError(f"yudao page failed: path={path} code={body.get('code')} msg={body.get('msg')}")
            data = body.get("data") or {}
            batch = data.get("list") or []
            rows.extend(batch)
            total = int(data.get("total") or len(rows))
            if len(rows) >= total or not batch:
                return rows
            page_no += 1

    def load(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        with httpx.Client(timeout=self.timeout) as client:
            token = self._login(client)
            models = self._page(client, token, "/ai/model/page")
            api_keys = self._page(client, token, "/ai/api-key/page")
        return models, api_keys


def load_yudao_api_configs(config: dict, used_names: set[str] | None = None) -> tuple[list[dict], list[dict], dict]:
    reg_cfg = config.get("model_registry") or {}
    api_cfg = reg_cfg.get("yudao_api") or {}
    status = YudaoRegistryStatus(enabled=True, source="yudao_api")

    base_url = _clean(api_cfg.get("base_url")) or _clean((config.get("yudao") or {}).get("base_url"))
    username = _clean(api_cfg.get("username"))
    password = _clean(api_cfg.get("password"))
    tenant_id = api_cfg.get("tenant_id")
    if tenant_id in (None, ""):
        tenant_id = (config.get("yudao") or {}).get("tenant_id")
    if not base_url or not username or not password:
        status.enabled = False
        status.skip("not_configured")
        return [], [], status.as_dict()

    platforms_cfg = api_cfg.get("platforms") or {}
    chat_adapters = _merge_adapters(DEFAULT_CHAT_ADAPTERS, platforms_cfg.get("chat"))
    embedding_adapters = _merge_adapters(DEFAULT_EMBEDDING_ADAPTERS, platforms_cfg.get("embedding"))
    try:
        rows, key_rows = YudaoApiRegistryClient(
            base_url=base_url,
            username=username,
            password=password,
            tenant_id=tenant_id,
            timeout=float(api_cfg.get("timeout") or 10.0),
            page_size=int(api_cfg.get("page_size") or 200),
        ).load()
        models, embeddings, status = build_yudao_model_configs(
            rows,
            key_rows,
            chat_adapters=chat_adapters,
            embedding_adapters=embedding_adapters,
            used_names=used_names,
            status=status,
        )
        return models, embeddings, status.as_dict()
    except Exception as exc:
        status.error = f"{type(exc).__name__}: {exc}"
        return [], [], status.as_dict()
