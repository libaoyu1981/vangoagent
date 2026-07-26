from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from app.security.network_policy import NetworkPolicy

from .ragflow import RagFlowConfig


class RagFlowIngestError(RuntimeError):
    def __init__(self, reason: str, safe_detail: str = ""):
        self.reason = reason
        self.safe_detail = _safe_error_message(safe_detail or reason)
        super().__init__(self.safe_detail or self.reason)

    def payload(self) -> dict[str, str]:
        return {"reason": self.reason, "detail": self.safe_detail}


@dataclass(frozen=True)
class RagFlowDataset:
    id: str
    name: str
    embedding_model: str = ""
    chunk_method: str = ""


@dataclass(frozen=True)
class RagFlowDocument:
    id: str
    name: str
    dataset_id: str
    run: str = ""
    progress: float = 0.0
    progress_msg: str = ""
    chunk_count: int = 0
    token_count: int = 0
    meta_fields: dict[str, Any] | None = None


class RagFlowIngestionAdapter:
    """Native HTTP ingestion adapter for RAGFlow REST API.

    Keep this separate from the retrieval adapter: ingestion uses multipart
    upload, document mutation and parse polling; retrieval stays read-only.
    """

    def __init__(
        self,
        config: RagFlowConfig,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.config = config
        self._client = client

    @classmethod
    def from_root_config(cls, config: dict[str, Any] | None) -> "RagFlowIngestionAdapter":
        root = dict(config or {})
        rag = dict(root.get("rag") or {})
        return cls(RagFlowConfig.from_config(rag.get("ragflow")))

    def validate_ready(self) -> None:
        if not self.config.enabled:
            raise RagFlowIngestError("provider_disabled", "RAGFlow provider is disabled")
        if not self.config.base_url:
            raise RagFlowIngestError("missing_base_url", "RAGFlow base_url is missing")
        if not self.config.api_key:
            raise RagFlowIngestError("missing_api_key", "RAGFlow api_key is missing")
        if not self.config.allowed_base_urls:
            raise RagFlowIngestError("missing_endpoint_allowlist", "RAGFlow endpoint allowlist is missing")
        if not self._base_url_allowed():
            raise RagFlowIngestError("endpoint_not_allowlisted", "RAGFlow base_url is not allowlisted")
        network = self._network_decision()
        if network is None or not network.allowed:
            raise RagFlowIngestError(network.reason if network else "endpoint_not_allowlisted", "RAGFlow endpoint is blocked")

    async def list_datasets(self, *, name: str | None = None, page_size: int = 30) -> list[RagFlowDataset]:
        # RAGFlow v0.26 treats the `name` query parameter as a permission-checked
        # exact lookup and returns "lacks permission" when the name is absent.
        # Keep lookup client-side so "not found" can fall through to create.
        limit = max(1, min(int(page_size), 100))
        pages = 10 if name else 1
        out: list[RagFlowDataset] = []
        for page in range(1, pages + 1):
            params: dict[str, Any] = {
                "page": page,
                "page_size": limit,
                "orderby": "create_time",
                "desc": True,
            }
            data = await self._request_json("GET", "/api/v1/datasets", params=params)
            rows = data.get("data") if isinstance(data, dict) else []
            if isinstance(rows, dict):
                rows = rows.get("data") or rows.get("datasets") or []
            if not isinstance(rows, list):
                return out
            batch = [_dataset_from_raw(item) for item in rows if isinstance(item, dict)]
            if name:
                matched = [item for item in batch if item.name == name]
                if matched:
                    return matched
            else:
                out.extend(batch)
            if len(batch) < limit:
                break
        return out

    async def create_dataset(
        self,
        *,
        name: str,
        description: str = "",
        embedding_model: str = "",
        chunk_method: str = "naive",
        permission: str = "me",
    ) -> RagFlowDataset:
        body: dict[str, Any] = {
            "name": name,
            "description": description,
            "permission": permission,
            "chunk_method": chunk_method or "naive",
        }
        if embedding_model:
            body["embedding_model"] = embedding_model
        data = await self._request_json("POST", "/api/v1/datasets", json=body)
        raw = data.get("data") if isinstance(data, dict) else {}
        if not isinstance(raw, dict):
            raise RagFlowIngestError("invalid_dataset_response", "RAGFlow create dataset returned invalid data")
        return _dataset_from_raw(raw)

    async def upload_document(self, *, dataset_id: str, file_path: str | Path, filename: str, content_type: str = "") -> RagFlowDocument:
        path = Path(file_path)
        blob = path.read_bytes()
        files = [("file", (filename, blob, content_type or "application/octet-stream"))]
        data = await self._request_json("POST", f"/api/v1/datasets/{dataset_id}/documents", files=files)
        rows = data.get("data") if isinstance(data, dict) else []
        if isinstance(rows, dict):
            raw = rows
        elif isinstance(rows, list) and rows:
            raw = rows[0]
        else:
            raise RagFlowIngestError("invalid_document_response", "RAGFlow upload returned no document")
        if not isinstance(raw, dict):
            raise RagFlowIngestError("invalid_document_response", "RAGFlow upload returned invalid document")
        return _document_from_raw(raw, dataset_id=dataset_id)

    async def update_document_metadata(self, *, dataset_id: str, document_id: str, meta_fields: dict[str, Any]) -> RagFlowDocument:
        await self._request_json(
            "PATCH",
            f"/api/v1/datasets/{dataset_id}/documents/{document_id}",
            json={"meta_fields": meta_fields},
        )
        # PATCH may return a partial document body without meta_fields. Fetch
        # after mutation so downstream verification checks persisted metadata.
        return await self.get_document(dataset_id=dataset_id, document_id=document_id)

    async def set_document_enabled(self, *, dataset_id: str, document_id: str, enabled: bool) -> None:
        await self._request_json(
            "PATCH",
            f"/api/v1/datasets/{dataset_id}/documents/{document_id}",
            json={"enabled": bool(enabled)},
        )

    async def trigger_parse(self, *, dataset_id: str, document_id: str) -> None:
        await self._request_json("POST", f"/api/v1/datasets/{dataset_id}/chunks", json={"document_ids": [document_id]})

    async def stop_parse(self, *, dataset_id: str, document_id: str) -> None:
        await self._request_json("DELETE", f"/api/v1/datasets/{dataset_id}/chunks", json={"document_ids": [document_id]})

    async def delete_document(self, *, dataset_id: str, document_id: str) -> None:
        await self._request_json(
            "DELETE",
            f"/api/v1/datasets/{dataset_id}/documents",
            json={"ids": [document_id], "delete_all": False},
        )

    async def get_document(self, *, dataset_id: str, document_id: str) -> RagFlowDocument:
        data = await self._request_json(
            "GET",
            f"/api/v1/datasets/{dataset_id}/documents",
            params={"page": 1, "page_size": 1, "id": document_id},
        )
        raw = data.get("data") if isinstance(data, dict) else {}
        docs = raw.get("docs") if isinstance(raw, dict) else raw
        if isinstance(docs, list) and docs:
            return _document_from_raw(docs[0], dataset_id=dataset_id)
        raise RagFlowIngestError("document_not_found", "RAGFlow document not found")

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        files: list[tuple[str, tuple[str, bytes, str]]] | None = None,
    ) -> dict[str, Any]:
        self.validate_ready()
        headers = {"Authorization": f"Bearer {self.config.api_key}"}
        if files is None:
            headers["Content-Type"] = "application/json"
        url = _join(self.config.base_url, path)
        started = time.perf_counter()
        try:
            if self._client is not None:
                response = await self._client.request(
                    method,
                    url,
                    json=json,
                    params=params,
                    files=files,
                    headers=headers,
                    timeout=max(1.0, float(self.config.timeout_seconds or 10.0)),
                )
            else:
                async with httpx.AsyncClient(timeout=max(1.0, float(self.config.timeout_seconds or 10.0))) as client:
                    response = await client.request(method, url, json=json, params=params, files=files, headers=headers)
        except httpx.HTTPError as exc:
            raise RagFlowIngestError("http_error", str(exc)) from exc
        if response.status_code >= 400:
            raise RagFlowIngestError("http_status_error", f"RAGFlow HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise RagFlowIngestError("invalid_json", "RAGFlow returned invalid JSON") from exc
        if not isinstance(data, dict):
            return {"code": 0, "data": data, "elapsed_ms": int((time.perf_counter() - started) * 1000)}
        code = data.get("code")
        if code not in (0, None):
            raise RagFlowIngestError("provider_error", str(data.get("message") or data.get("msg") or "RAGFlow request failed"))
        data.setdefault("elapsed_ms", int((time.perf_counter() - started) * 1000))
        return data

    def _base_url_allowed(self) -> bool:
        base = _origin(self.config.base_url)
        return bool(base and base in {_origin(item) for item in self.config.allowed_base_urls if _origin(item)})

    def _network_decision(self):
        if not self.config.base_url:
            return None
        parsed = urlparse(self.config.base_url)
        host = (parsed.hostname or "").lower()
        allow_private_hosts = (host,) if self.config.allow_private_base_urls and host else ()
        return NetworkPolicy(
            allowed_base_urls=tuple(self.config.allowed_base_urls),
            allow_private_hosts=allow_private_hosts,
            resolve_dns=False,
        ).validate_url(self.config.base_url)


def _dataset_from_raw(raw: dict[str, Any]) -> RagFlowDataset:
    return RagFlowDataset(
        id=str(raw.get("id") or raw.get("dataset_id") or ""),
        name=str(raw.get("name") or ""),
        embedding_model=str(raw.get("embedding_model") or raw.get("embd_id") or ""),
        chunk_method=str(raw.get("chunk_method") or raw.get("parser_id") or ""),
    )


def _document_from_raw(raw: dict[str, Any], *, dataset_id: str = "") -> RagFlowDocument:
    run = raw.get("run")
    if isinstance(run, int):
        run = {0: "UNSTART", 1: "RUNNING", 2: "CANCEL", 3: "DONE", 4: "FAIL"}.get(run, str(run))
    return RagFlowDocument(
        id=str(raw.get("id") or raw.get("document_id") or ""),
        name=str(raw.get("name") or raw.get("document_name") or ""),
        dataset_id=str(raw.get("dataset_id") or raw.get("kb_id") or dataset_id),
        run=str(run or ""),
        progress=_float(raw.get("progress")),
        progress_msg=str(raw.get("progress_msg") or ""),
        chunk_count=_int(raw.get("chunk_count") if raw.get("chunk_count") is not None else raw.get("chunk_num")),
        token_count=_int(raw.get("token_count") if raw.get("token_count") is not None else raw.get("token_num")),
        meta_fields=dict(raw.get("meta_fields") or raw.get("document_metadata") or raw.get("metadata") or {}),
    )


def _join(base_url: str, path: str) -> str:
    return urljoin(base_url.rstrip("/") + "/", path.lstrip("/"))


def _origin(url: str) -> str:
    parsed = urlparse(str(url or ""))
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")


def _safe_error_message(message: str) -> str:
    text = str(message or "")
    for marker in ("Bearer ", "sk-", "AKIA", "api_key", "Authorization"):
        if marker in text:
            return "redacted provider error"
    return text[:240]


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _float(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0
