from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urljoin, urlparse

import httpx

from app.security.network_policy import NetworkPolicy
from vango_harness.context import RunContext
from vango_harness.run_events import record_run_event

from .provider import (
    FILE_CENTER_MANAGED_BY,
    KnowledgeMapping,
    RagChunk,
    RagProviderError,
    RagProviderRegistry,
    RagRetrieveRequest,
    RagRetrieveResult,
    mapping_from_config,
)


@dataclass(frozen=True)
class RagFlowConfig:
    enabled: bool = False
    base_url: str = ""
    api_key: str = ""
    allowed_base_urls: tuple[str, ...] = ()
    retrieval_path: str = "/api/v1/retrieval"
    health_path: str = "/api/v1/system/healthz"
    timeout_seconds: float = 10.0
    page_size: int = 20
    vector_similarity_weight: float | None = None
    top_k: int | None = None
    similarity_threshold: float | None = None
    allow_private_base_urls: bool = False

    @classmethod
    def from_config(cls, raw: dict[str, Any] | None) -> "RagFlowConfig":
        raw = dict(raw or {})
        return cls(
            enabled=_truthy(raw.get("enabled", False)),
            base_url=str(raw.get("base_url") or ""),
            api_key=str(raw.get("api_key") or ""),
            allowed_base_urls=_tuple(raw.get("allowed_base_urls")),
            retrieval_path=str(raw.get("retrieval_path") or "/api/v1/retrieval"),
            health_path=str(raw.get("health_path") or "/api/v1/system/healthz"),
            timeout_seconds=float(raw.get("timeout_seconds") or 10.0),
            page_size=int(raw.get("page_size") or 20),
            vector_similarity_weight=_float_or_none(raw.get("vector_similarity_weight")),
            top_k=_int_or_none(raw.get("top_k")),
            similarity_threshold=_float_or_none(raw.get("similarity_threshold")),
            allow_private_base_urls=_truthy(raw.get("allow_private_base_urls", False)),
        )


class RagFlowProviderAdapter:
    name = "ragflow"

    def __init__(
        self,
        config: RagFlowConfig,
        *,
        client: httpx.AsyncClient | None = None,
    ):
        self.config = config
        self._client = client
        self._last_health: dict[str, Any] | None = None
        self._last_error: str = ""

    def status(self) -> dict[str, Any]:
        endpoint = _safe_endpoint_label(self.config.base_url)
        validation = self._validate_runtime_config(require_key=False)
        network = self._network_decision()
        state = "ready" if self.config.enabled and not validation else "disabled"
        if self.config.enabled and validation:
            state = "misconfigured"
        return {
            "name": self.name,
            "enabled": self.config.enabled,
            "state": state,
            "endpoint": endpoint,
            "endpoint_allowlisted": self._base_url_allowed(),
            "allowed_endpoint_count": len(self.config.allowed_base_urls),
            "api_key_present": bool(self.config.api_key),
            "retrieval_path": self.config.retrieval_path,
            "health_path": self.config.health_path,
            "last_error": self._last_error,
            "last_health": self._last_health,
            "production_answering": False,
            "chat_completion_allowed": False,
            "network_policy": network.to_dict() if network else {},
            "network_deny_reason": "" if network and network.allowed else (network.reason if network else ""),
        }

    async def health(self) -> dict[str, Any]:
        reason = self._validate_runtime_config(require_key=False)
        if reason:
            self._last_health = {"status": "disabled", "reason": reason}
            return dict(self._last_health)
        url = _join(self.config.base_url, self.config.health_path)
        try:
            data = await self._request_json("GET", url, auth=False)
            status = str(data.get("status") or "unknown") if isinstance(data, dict) else "unknown"
            self._last_health = {
                "status": status,
                "db": data.get("db") if isinstance(data, dict) else None,
                "redis": data.get("redis") if isinstance(data, dict) else None,
                "doc_engine": data.get("doc_engine") if isinstance(data, dict) else None,
                "storage": data.get("storage") if isinstance(data, dict) else None,
            }
            self._last_error = "" if status == "ok" else "health_not_ok"
            return dict(self._last_health)
        except RagProviderError as exc:
            self._last_error = exc.safe_detail or exc.reason
            self._last_health = {"status": "error", "reason": exc.reason}
            return dict(self._last_health)

    async def retrieve(self, request: RagRetrieveRequest, ctx: RunContext) -> RagRetrieveResult:
        reason = self._validate_runtime_config(require_key=True)
        if reason:
            raise RagProviderError(reason, "RAGFlow provider is not ready")
        network = self._network_decision()
        if network and network.private_exception:
            await record_run_event(ctx, "network_private_exception_used", {
                "provider": self.name,
                "endpoint": _safe_endpoint_label(self.config.base_url),
                "reason": "ragflow_local_private_endpoint_exception",
                "network_policy": network.to_dict(),
            })
        mappings = list(request.knowledge_mappings)
        if not mappings:
            raise RagProviderError("knowledge_mapping_required", "RAGFlow knowledge mapping is required")
        if len({mapping.provider for mapping in mappings}) != 1:
            raise RagProviderError("mixed_provider_request", "RAG retrieval request mixes providers")

        dataset_ids: list[str] = []
        document_ids: list[str] = []
        for mapping in mappings:
            dataset_ids.extend(mapping.dataset_ids)
            document_ids.extend(mapping.document_ids)
        if not dataset_ids and not document_ids:
            raise RagProviderError("dataset_mapping_required", "RAGFlow dataset/document mapping is required")
        if document_ids and _has_metadata_condition(request.metadata_filter):
            raise RagProviderError(
                "metadata_document_filter_conflict",
                "RAGFlow document_ids cannot be combined with metadata_condition",
            )

        payload: dict[str, Any] = {
            "question": request.query,
            "dataset_ids": _dedupe(dataset_ids),
            "page": 1,
            "page_size": max(1, min(int(self.config.page_size or request.top_k), 100)),
            "top_k": int(self.config.top_k or request.top_k),
            "metadata_condition": request.metadata_filter,
            "include_metadata": True,
        }
        if document_ids:
            payload["document_ids"] = _dedupe(document_ids)
        threshold = self.config.similarity_threshold
        if threshold is None:
            threshold = request.score_threshold
        payload["similarity_threshold"] = float(threshold)
        if self.config.vector_similarity_weight is not None:
            payload["vector_similarity_weight"] = float(self.config.vector_similarity_weight)

        started = time.perf_counter()
        url = _join(self.config.base_url, self.config.retrieval_path)
        try:
            data = await self._request_json("POST", url, json=payload, auth=True)
        except RagProviderError as exc:
            if _should_fallback_on_retrieval_error(exc, mappings):
                return await self._retrieve_via_chunk_listing(
                    request,
                    mappings,
                    message=exc.safe_detail or exc.reason,
                    started=started,
                )
            raise
        elapsed_ms = int((time.perf_counter() - started) * 1000)

        code = data.get("code") if isinstance(data, dict) else None
        if code not in (0, None):
            message = str(data.get("message") or "RAGFlow retrieval failed") if isinstance(data, dict) else "RAGFlow retrieval failed"
            if _should_fallback_to_chunk_listing(message, mappings):
                return await self._retrieve_via_chunk_listing(
                    request,
                    mappings,
                    message=message,
                    started=started,
                )
            self._last_error = "retrieval_failed"
            raise RagProviderError("retrieval_failed", _safe_error_message(message))

        doc_metadata = await self._fetch_document_metadata(data, mappings)
        chunks = self._normalize_chunks(data, mappings, doc_metadata)
        if not chunks and _should_fallback_on_empty_result(mappings):
            return await self._retrieve_via_chunk_listing(
                request,
                mappings,
                message="empty_retrieval",
                started=started,
            )
        self._last_error = ""
        return RagRetrieveResult(
            provider=self.name,
            chunks=tuple(chunks),
            candidate_count=len(chunks),
            filtered_count=len(chunks),
            metadata_filter=request.metadata_filter,
            metrics={
                "elapsed_ms": elapsed_ms,
                "page_size": payload["page_size"],
                "top_k": payload["top_k"],
                "dataset_count": len(payload["dataset_ids"]),
            },
        )

    async def _retrieve_via_chunk_listing(
        self,
        request: RagRetrieveRequest,
        mappings: list[KnowledgeMapping],
        *,
        message: str,
        started: float,
    ) -> RagRetrieveResult:
        chunks: list[RagChunk] = []
        document_count = 0
        page_size = max(1, min(max(int(self.config.page_size or request.top_k), request.top_k * 3), 100))
        for mapping in mappings:
            for dataset_id in mapping.dataset_ids:
                docs = await self._fallback_documents(dataset_id, mapping.document_ids)
                for doc in docs:
                    document_id = str(doc.get("id") or "")
                    if not document_id:
                        continue
                    metadata = _metadata_from_document(doc, mapping, dataset_id)
                    if not _metadata_condition_matches(metadata, request.metadata_filter):
                        continue
                    document_count += 1
                    doc_chunks = await self._fallback_chunks(dataset_id, document_id, request.query, page_size)
                    chunks.extend(_chunks_from_fallback_response(doc_chunks, mapping, dataset_id, metadata, request.query))

        chunks.sort(key=lambda chunk: float(chunk.score), reverse=True)
        chunks = chunks[: max(1, int(request.top_k))]
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        self._last_error = ""
        return RagRetrieveResult(
            provider=self.name,
            chunks=tuple(chunks),
            candidate_count=len(chunks),
            filtered_count=len(chunks),
            metadata_filter=request.metadata_filter,
            metrics={
                "elapsed_ms": elapsed_ms,
                "page_size": page_size,
                "top_k": int(request.top_k),
                "dataset_count": sum(len(mapping.dataset_ids) for mapping in mappings),
                "document_count": document_count,
                "fallback": "chunk_listing",
                "fallback_reason": _safe_error_message(message),
            },
        )

    async def _fallback_documents(
        self,
        dataset_id: str,
        document_ids: tuple[str, ...] | list[str],
    ) -> list[dict[str, Any]]:
        if document_ids:
            docs: list[dict[str, Any]] = []
            for document_id in document_ids:
                path = f"/api/v1/datasets/{dataset_id}/documents?page=1&page_size=1&id={quote(str(document_id), safe='')}"
                data = await self._request_json("GET", _join(self.config.base_url, path), auth=True)
                docs.extend(_documents_from_response(data))
            return docs

        docs = []
        page_size = 100
        for page in range(1, 21):
            path = f"/api/v1/datasets/{dataset_id}/documents?page={page}&page_size={page_size}"
            data = await self._request_json("GET", _join(self.config.base_url, path), auth=True)
            batch = _documents_from_response(data)
            docs.extend(batch)
            total = _total_from_response(data)
            if len(batch) < page_size or (total is not None and len(docs) >= total):
                break
        return docs

    async def _fallback_chunks(
        self,
        dataset_id: str,
        document_id: str,
        query: str,
        page_size: int,
    ) -> list[dict[str, Any]]:
        query_part = f"&keywords={quote(query, safe='')}" if query else ""
        path = (
            f"/api/v1/datasets/{dataset_id}/documents/{quote(document_id, safe='')}/chunks"
            f"?page=1&page_size={page_size}{query_part}"
        )
        data = await self._request_json("GET", _join(self.config.base_url, path), auth=True)
        raw = data.get("data") if isinstance(data, dict) else {}
        chunks = raw.get("chunks") if isinstance(raw, dict) else []
        if isinstance(chunks, dict):
            return [item for item in chunks.values() if isinstance(item, dict)]
        return [item for item in chunks if isinstance(item, dict)] if isinstance(chunks, list) else []

    async def _request_json(self, method: str, url: str, *, auth: bool, json: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if auth:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        try:
            if self._client is not None:
                response = await self._client.request(method, url, json=json, headers=headers, timeout=self.config.timeout_seconds)
            else:
                async with httpx.AsyncClient(timeout=self.config.timeout_seconds) as client:
                    response = await client.request(method, url, json=json, headers=headers)
        except httpx.HTTPError as exc:
            raise RagProviderError("http_error", _safe_error_message(str(exc))) from exc
        if response.status_code >= 400:
            raise RagProviderError("http_status_error", f"RAGFlow HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise RagProviderError("invalid_json", "RAGFlow returned invalid JSON") from exc
        return data if isinstance(data, dict) else {"data": data}

    async def _fetch_document_metadata(
        self,
        data: dict[str, Any],
        mappings: list[KnowledgeMapping],
    ) -> dict[tuple[str, str], dict[str, Any]]:
        """Fetch RAGFlow document meta_fields for chunks that omit metadata."""
        raw_data = data.get("data") if isinstance(data, dict) else {}
        raw_chunks = raw_data.get("chunks") if isinstance(raw_data, dict) else []
        if isinstance(raw_chunks, dict):
            raw_chunks = list(raw_chunks.values())
        if not isinstance(raw_chunks, list):
            return {}

        wanted: dict[str, set[str]] = {}
        for item in raw_chunks:
            if not isinstance(item, dict):
                continue
            if any(isinstance(item.get(key), dict) and item.get(key) for key in ("metadata", "meta", "document_metadata")):
                continue
            dataset_id = str(item.get("kb_id") or item.get("dataset_id") or "")
            document_id = str(item.get("document_id") or item.get("doc_id") or "")
            if dataset_id and document_id:
                wanted.setdefault(dataset_id, set()).add(document_id)
        if not wanted:
            return {}

        allowed_datasets = {dataset_id for mapping in mappings for dataset_id in mapping.dataset_ids}
        out: dict[tuple[str, str], dict[str, Any]] = {}
        for dataset_id, document_ids in wanted.items():
            if allowed_datasets and dataset_id not in allowed_datasets:
                continue
            for document_id in document_ids:
                path = f"/api/v1/datasets/{dataset_id}/documents?page=1&page_size=1&id={document_id}"
                try:
                    doc_data = await self._request_json("GET", _join(self.config.base_url, path), auth=True)
                except RagProviderError:
                    continue
                metadata = _document_metadata_from_response(doc_data, document_id)
                if metadata:
                    out[(dataset_id, document_id)] = metadata
        return out

    def _normalize_chunks(
        self,
        data: dict[str, Any],
        mappings: list[KnowledgeMapping],
        doc_metadata: dict[tuple[str, str], dict[str, Any]] | None = None,
    ) -> list[RagChunk]:
        raw_data = data.get("data") if isinstance(data, dict) else {}
        raw_chunks = raw_data.get("chunks") if isinstance(raw_data, dict) else []
        if isinstance(raw_chunks, dict):
            raw_chunks = list(raw_chunks.values())
        if not isinstance(raw_chunks, list):
            return []

        dataset_to_mapping: dict[str, KnowledgeMapping] = {}
        for mapping in mappings:
            for dataset_id in mapping.dataset_ids:
                dataset_to_mapping[str(dataset_id)] = mapping

        chunks: list[RagChunk] = []
        for item in raw_chunks:
            if not isinstance(item, dict):
                continue
            dataset_id = str(item.get("kb_id") or item.get("dataset_id") or "")
            mapping = dataset_to_mapping.get(dataset_id) or mappings[0]
            metadata = _metadata_from_chunk(item, mapping)
            document_id = str(item.get("document_id") or item.get("doc_id") or "")
            metadata.update((doc_metadata or {}).get((dataset_id, document_id), {}))
            score = _float_or_none(item.get("similarity") or item.get("score")) or 0.0
            chunks.append(
                RagChunk(
                    provider=self.name,
                    knowledge_id=mapping.knowledge_id,
                    document_id=document_id,
                    chunk_id=str(item.get("id") or item.get("chunk_id") or ""),
                    content=str(item.get("content") or ""),
                    score=score,
                    metadata=metadata,
                    source_uri=str(item.get("url") or metadata.get("url") or metadata.get("detail_url") or ""),
                    title=str(item.get("document_name") or metadata.get("title") or metadata.get("document_name") or ""),
                )
            )
        return chunks

    def _validate_runtime_config(self, *, require_key: bool) -> str:
        if not self.config.enabled:
            return "provider_disabled"
        if not self.config.base_url:
            return "missing_base_url"
        if not self.config.allowed_base_urls:
            return "missing_endpoint_allowlist"
        if not self._base_url_allowed():
            return "endpoint_not_allowlisted"
        network = self._network_decision()
        if network is None:
            return "endpoint_not_allowlisted"
        if not network.allowed:
            return network.reason
        if require_key and not self.config.api_key:
            return "missing_api_key"
        if _unsafe_path(self.config.retrieval_path) or _unsafe_path(self.config.health_path):
            return "unsafe_endpoint_path"
        return ""

    def _base_url_allowed(self) -> bool:
        base = _origin(self.config.base_url)
        if not base:
            return False
        return base in {_origin(item) for item in self.config.allowed_base_urls if _origin(item)}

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


def build_rag_registry(config: dict[str, Any] | None, *, config_store: Any | None = None) -> RagProviderRegistry:
    root = dict(config or {})
    rag_cfg = dict(root.get("rag") or {})
    registry = RagProviderRegistry()
    ragflow_cfg = RagFlowConfig.from_config(rag_cfg.get("ragflow"))
    registry.register_provider(RagFlowProviderAdapter(ragflow_cfg))

    from .knowledge_registry import KnowledgeRegistryStore

    for mapping in KnowledgeRegistryStore.from_config(root, config_store=config_store).runtime_mappings():
        registry.register_knowledge(mapping)
    return registry


def _metadata_from_chunk(item: dict[str, Any], mapping: KnowledgeMapping) -> dict[str, Any]:
    metadata = {}
    for key in ("metadata", "meta", "document_metadata"):
        value = item.get(key)
        if isinstance(value, dict):
            metadata.update(value)
    metadata.setdefault("knowledge_id", mapping.knowledge_id)
    if "dataset_id" not in metadata:
        metadata["dataset_id"] = str(item.get("kb_id") or item.get("dataset_id") or "")
    if item.get("document_name") and "title" not in metadata:
        metadata["title"] = item["document_name"]
    return metadata


def _document_metadata_from_response(data: dict[str, Any], document_id: str) -> dict[str, Any]:
    raw = data.get("data") if isinstance(data, dict) else {}
    docs = raw.get("docs") if isinstance(raw, dict) else None
    if docs is None and isinstance(raw, list):
        docs = raw
    if not isinstance(docs, list):
        return {}
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        if str(doc.get("id") or "") != str(document_id):
            continue
        for key in ("meta_fields", "metadata", "document_metadata"):
            value = doc.get(key)
            if isinstance(value, dict):
                return dict(value)
    return {}


def _documents_from_response(data: dict[str, Any]) -> list[dict[str, Any]]:
    raw = data.get("data") if isinstance(data, dict) else {}
    docs = raw.get("docs") if isinstance(raw, dict) else None
    if docs is None and isinstance(raw, list):
        docs = raw
    if not isinstance(docs, list):
        return []
    return [doc for doc in docs if isinstance(doc, dict)]


def _total_from_response(data: dict[str, Any]) -> int | None:
    raw = data.get("data") if isinstance(data, dict) else {}
    if not isinstance(raw, dict):
        return None
    for key in ("total", "count"):
        value = raw.get(key)
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


def _metadata_from_document(doc: dict[str, Any], mapping: KnowledgeMapping, dataset_id: str) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    for key in ("meta_fields", "metadata", "document_metadata"):
        value = doc.get(key)
        if isinstance(value, dict):
            metadata.update(value)
    metadata.setdefault("knowledge_id", mapping.knowledge_id)
    metadata.setdefault("dataset_id", dataset_id)
    metadata.setdefault("document_id", str(doc.get("id") or ""))
    if doc.get("name") and "title" not in metadata:
        metadata["title"] = doc["name"]
    if doc.get("location") and "document_name" not in metadata:
        metadata["document_name"] = doc["location"]
    return metadata


def _chunks_from_fallback_response(
    raw_chunks: list[dict[str, Any]],
    mapping: KnowledgeMapping,
    dataset_id: str,
    document_metadata: dict[str, Any],
    query: str,
) -> list[RagChunk]:
    chunks: list[RagChunk] = []
    for rank, item in enumerate(raw_chunks):
        metadata = _metadata_from_chunk(item, mapping)
        metadata.update(document_metadata)
        document_id = str(item.get("document_id") or item.get("doc_id") or document_metadata.get("document_id") or "")
        title = str(
            item.get("document_name")
            or item.get("docnm_kwd")
            or metadata.get("title")
            or metadata.get("document_name")
            or ""
        )
        content = str(item.get("content") or item.get("content_with_weight") or "")
        chunks.append(
            RagChunk(
                provider="ragflow",
                knowledge_id=mapping.knowledge_id,
                document_id=document_id,
                chunk_id=str(item.get("id") or item.get("chunk_id") or ""),
                content=content,
                score=_fallback_score(query, content, rank),
                metadata={**metadata, "dataset_id": dataset_id},
                source_uri=str(item.get("url") or metadata.get("url") or metadata.get("detail_url") or ""),
                title=title,
            )
        )
    return chunks


def _metadata_condition_matches(metadata: dict[str, Any], condition: dict[str, Any] | None) -> bool:
    if not isinstance(condition, dict) or not condition:
        return True
    checks = [item for item in condition.get("conditions") or [] if isinstance(item, dict)]
    if not checks:
        return True
    results = [_metadata_single_condition_matches(metadata, item) for item in checks]
    logic = str(condition.get("logic") or "and").lower()
    return any(results) if logic == "or" else all(results)


def _metadata_single_condition_matches(metadata: dict[str, Any], condition: dict[str, Any]) -> bool:
    name = str(condition.get("name") or "")
    op = str(condition.get("comparison_operator") or "is").lower()
    expected = condition.get("value")
    actual = metadata.get(name)
    if op in {"=", "is"}:
        return str(actual) == str(expected)
    if op in {"!=", "not is"}:
        return str(actual) != str(expected)
    if op == "contains":
        return str(expected).lower() in str(actual).lower()
    if op == "not contains":
        return str(expected).lower() not in str(actual).lower()
    if op == "in":
        return actual in expected if isinstance(expected, (list, tuple, set)) else str(actual) in str(expected)
    if op == "not in":
        return actual not in expected if isinstance(expected, (list, tuple, set)) else str(actual) not in str(expected)
    if op == "empty":
        return actual in (None, "", [], {})
    if op == "not empty":
        return actual not in (None, "", [], {})
    return True


def _fallback_score(query: str, content: str, rank: int) -> float:
    query_tokens = _score_tokens(query)
    content_tokens = _score_tokens(content)
    if not query_tokens:
        return max(0.3, 0.8 - rank * 0.02)
    overlap = len(query_tokens & content_tokens) / max(1, len(query_tokens))
    return max(0.3, min(0.95, 0.55 + overlap * 0.35 - rank * 0.015))


def _score_tokens(value: str) -> set[str]:
    return {
        char.lower()
        for char in str(value or "")
        if char.isalnum() or "\u4e00" <= char <= "\u9fff"
    }


def _should_fallback_to_chunk_listing(message: str, mappings: list[KnowledgeMapping]) -> bool:
    if not mappings or not any(mapping.dataset_ids for mapping in mappings):
        return False
    text = str(message or "")
    return "AssertionError" in text


def _should_fallback_on_empty_result(mappings: list[KnowledgeMapping]) -> bool:
    return bool(mappings) and all(_is_file_center_runtime_mapping(mapping) for mapping in mappings)


def _should_fallback_on_retrieval_error(exc: RagProviderError, mappings: list[KnowledgeMapping]) -> bool:
    return exc.reason == "http_error" and _should_fallback_on_empty_result(mappings)


def _is_file_center_runtime_mapping(mapping: KnowledgeMapping) -> bool:
    schema = mapping.metadata_schema or {}
    return (
        str(schema.get("managed_by") or "") == FILE_CENTER_MANAGED_BY
        and str(schema.get("source") or "") == "file_center_runtime"
    )


def _join(base_url: str, path: str) -> str:
    return urljoin(base_url.rstrip("/") + "/", path.lstrip("/"))


def _origin(url: str) -> str:
    parsed = urlparse(str(url or ""))
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")


def _safe_endpoint_label(url: str) -> str:
    parsed = urlparse(str(url or ""))
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


def _unsafe_path(path: str) -> bool:
    text = str(path or "")
    return not text.startswith("/") or text.startswith("//") or "://" in text


def _safe_error_message(message: str) -> str:
    text = str(message or "")
    for marker in ("Bearer ", "sk-", "AKIA"):
        if marker in text:
            return "redacted provider error"
    return text[:240]


def _has_metadata_condition(value: Any) -> bool:
    if not isinstance(value, dict) or not value:
        return False
    conditions = value.get("conditions")
    if isinstance(conditions, list):
        return any(isinstance(item, dict) and bool(item) for item in conditions)
    return any(item not in (None, "", [], {}) for item in value.values())


def _tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,) if value else ()
    return tuple(str(item) for item in value if item not in (None, ""))


def _dedupe(values: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        if value and value not in seen:
            out.append(value)
            seen.add(value)
    return out


def _float_or_none(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _truthy(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in {"", "0", "false", "no", "off"}
