from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.rag.provider import FILE_CENTER_MANAGED_BY, KnowledgeMapping, RagProviderError, RagRetrieveRequest, build_metadata_condition
from app.rag.ragflow import RagFlowConfig, RagFlowProviderAdapter
from vango_harness.context import Identity, RunContext


def _ctx(tenant_id: str = "tenant-a") -> RunContext:
    ctx = RunContext(
        run_id="r",
        thread_id="t",
        tenant_id=tenant_id,
        identity=Identity(user_id="u", attrs={"data_scope": "ALL", "data_scope_version": "v1"}),
        project="biao",
    )
    ctx.state["agent_profile"] = "biao"
    return ctx


def _mapping() -> KnowledgeMapping:
    return KnowledgeMapping(
        knowledge_id="kb-biao",
        provider="ragflow",
        dataset_ids=("dataset-1",),
        project="biao",
        profiles=("biao",),
        enabled=True,
    )


def _file_center_mapping() -> KnowledgeMapping:
    return KnowledgeMapping(
        knowledge_id="yanchang_default_files",
        provider="ragflow",
        dataset_ids=("dataset-file",),
        project="yanchang",
        profiles=(),
        enabled=True,
        metadata_schema={
            "managed_by": FILE_CENTER_MANAGED_BY,
            "source": "file_center_runtime",
        },
    )


def _config(**overrides) -> RagFlowConfig:
    values = {
        "enabled": True,
        "base_url": "http://127.0.0.1:9380",
        "api_key": "super-secret",
        "allowed_base_urls": ("http://127.0.0.1:9380",),
        "allow_private_base_urls": True,
        "similarity_threshold": 0.0,
    }
    values.update(overrides)
    return RagFlowConfig(**values)


def test_ragflow_retrieval_payload_uses_official_endpoint_and_metadata_condition():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "chunks": [
                        {
                            "id": "chunk-1",
                            "content": "trusted evidence",
                            "document_id": "doc-1",
                            "kb_id": "dataset-1",
                            "similarity": 0.92,
                            "document_name": "Doc 1",
                            "metadata": {
                                "tenant_id": "tenant-a",
                                "project": "biao",
                                "knowledge_id": "kb-biao",
                                "profile_key": "biao",
                                "data_scope_version": "v1",
                                "source_id": "src-1",
                            },
                        }
                    ]
                },
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = RagFlowProviderAdapter(_config(), client=client)
    ctx = _ctx()
    mapping = _mapping()
    condition = build_metadata_condition(ctx, mapping)

    result = asyncio.run(
        adapter.retrieve(
            RagRetrieveRequest(
                query="find notice",
                knowledge_ids=("kb-biao",),
                knowledge_mappings=(mapping,),
                metadata_filter=condition,
                score_threshold=0.0,
            ),
            ctx,
        )
    )
    asyncio.run(client.aclose())

    assert seen["url"] == "http://127.0.0.1:9380/api/v1/retrieval"
    assert seen["authorization"] == "Bearer super-secret"
    assert seen["body"]["question"] == "find notice"
    assert seen["body"]["dataset_ids"] == ["dataset-1"]
    assert seen["body"]["metadata_condition"] == condition
    assert result.chunks[0].source_id() == "src-1"
    assert result.chunks[0].content == "trusted evidence"


def test_file_center_project_space_metadata_condition_omits_agent_profile():
    ctx = _ctx(tenant_id="1")
    ctx.project = "yanchang"
    ctx.state["agent_profile"] = "yanchang"

    condition = build_metadata_condition(ctx, _file_center_mapping())
    fields = {item["name"]: item["value"] for item in condition["conditions"]}

    assert fields["tenant_id"] == "1"
    assert fields["project"] == "yanchang"
    assert fields["knowledge_id"] == "yanchang_default_files"
    assert "profile_key" not in fields


def test_ragflow_health_uses_healthz_without_authorization():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("authorization")
        return httpx.Response(200, json={"db": "ok", "redis": "ok", "doc_engine": "ok", "storage": "ok", "status": "ok"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = RagFlowProviderAdapter(_config(), client=client)

    health = asyncio.run(adapter.health())
    asyncio.run(client.aclose())

    assert seen["url"] == "http://127.0.0.1:9380/api/v1/system/healthz"
    assert seen["authorization"] is None
    assert health["status"] == "ok"


def test_ragflow_retrieval_backfills_document_metadata_from_documents_api():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if str(request.url).endswith("/api/v1/retrieval"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "chunks": [
                            {
                                "id": "chunk-1",
                                "content": "trusted evidence",
                                "document_id": "doc-1",
                                "kb_id": "dataset-1",
                                "similarity": 0.92,
                            }
                        ]
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "docs": [
                        {
                            "id": "doc-1",
                            "meta_fields": {
                                "tenant_id": "tenant-a",
                                "project": "biao",
                                "knowledge_id": "kb-biao",
                                "profile_key": "biao",
                                "acl_scope": "tenant",
                                "source_id": "src-1",
                                "doc_version": "v1",
                                "sensitivity": "internal",
                                "data_scope_version": "v1",
                            },
                        }
                    ]
                },
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = RagFlowProviderAdapter(_config(), client=client)
    ctx = _ctx()
    mapping = _mapping()

    result = asyncio.run(
        adapter.retrieve(
            RagRetrieveRequest(
                query="find notice",
                knowledge_ids=("kb-biao",),
                knowledge_mappings=(mapping,),
                metadata_filter=build_metadata_condition(ctx, mapping),
                score_threshold=0.0,
            ),
            ctx,
        )
    )
    asyncio.run(client.aclose())

    assert any("/api/v1/datasets/dataset-1/documents" in url for url in seen)
    assert result.chunks[0].metadata["tenant_id"] == "tenant-a"
    assert result.chunks[0].source_id() == "src-1"


def test_ragflow_retrieval_falls_back_to_document_chunks_on_assertion_error():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        seen.append(url)
        if url.endswith("/api/v1/retrieval"):
            return httpx.Response(200, json={"code": 100, "message": "AssertionError()"})
        if "/documents/doc-1/chunks" in url:
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "chunks": [
                            {
                                "id": "chunk-1",
                                "content": "供应链系统技术服务合同，费用为98450元。",
                                "document_id": "doc-1",
                                "dataset_id": "dataset-file",
                                "docnm_kwd": "contract.docx",
                            }
                        ]
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "docs": [
                        {
                            "id": "doc-1",
                            "name": "contract.docx",
                            "meta_fields": {
                                "tenant_id": "1",
                                "project": "yanchang",
                                "knowledge_id": "yanchang_default_files",
                                "profile_key": "default",
                                "acl_scope": "project:yanchang;profile:default",
                                "source_id": "file-1",
                                "doc_version": "v1",
                                "sensitivity": "internal",
                                "data_scope_version": "v1",
                            },
                        }
                    ],
                    "total": 1,
                },
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = RagFlowProviderAdapter(_config(), client=client)
    ctx = _ctx(tenant_id="1")
    ctx.project = "yanchang"
    ctx.state["agent_profile"] = "yanchang"
    mapping = _file_center_mapping()

    result = asyncio.run(
        adapter.retrieve(
            RagRetrieveRequest(
                query="供应链合同",
                knowledge_ids=("yanchang_default_files",),
                knowledge_mappings=(mapping,),
                metadata_filter=build_metadata_condition(ctx, mapping),
                score_threshold=0.0,
            ),
            ctx,
        )
    )
    asyncio.run(client.aclose())

    assert any(url.endswith("/api/v1/retrieval") for url in seen)
    assert any("/api/v1/datasets/dataset-file/documents?page=1&page_size=100" in url for url in seen)
    assert any("/api/v1/datasets/dataset-file/documents/doc-1/chunks" in url for url in seen)
    assert result.metrics["fallback"] == "chunk_listing"
    assert result.chunks[0].source_id() == "file-1"
    assert result.chunks[0].title == "contract.docx"
    assert "技术服务合同" in result.chunks[0].content


def test_file_center_retrieval_falls_back_to_document_chunks_on_empty_result():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        seen.append(url)
        if url.endswith("/api/v1/retrieval"):
            return httpx.Response(200, json={"code": 0, "data": {"chunks": []}})
        if "/documents/doc-1/chunks" in url:
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "chunks": [
                            {
                                "id": "chunk-1",
                                "content": "供应链合同服务范围。",
                                "document_id": "doc-1",
                                "dataset_id": "dataset-file",
                            }
                        ]
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "docs": [
                        {
                            "id": "doc-1",
                            "name": "contract.docx",
                            "meta_fields": {
                                "tenant_id": "1",
                                "project": "yanchang",
                                "knowledge_id": "yanchang_default_files",
                                "profile_key": "default",
                                "acl_scope": "project:yanchang;profile:default",
                                "source_id": "file-1",
                                "doc_version": "v1",
                                "sensitivity": "internal",
                                "data_scope_version": "v1",
                            },
                        }
                    ],
                    "total": 1,
                },
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = RagFlowProviderAdapter(_config(), client=client)
    ctx = _ctx(tenant_id="1")
    ctx.project = "yanchang"
    ctx.state["agent_profile"] = "yanchang"
    mapping = _file_center_mapping()

    result = asyncio.run(
        adapter.retrieve(
            RagRetrieveRequest(
                query="供应链合同",
                knowledge_ids=("yanchang_default_files",),
                knowledge_mappings=(mapping,),
                metadata_filter=build_metadata_condition(ctx, mapping),
                score_threshold=0.0,
            ),
            ctx,
        )
    )
    asyncio.run(client.aclose())

    assert any(url.endswith("/api/v1/retrieval") for url in seen)
    assert any("/documents/doc-1/chunks" in url for url in seen)
    assert result.metrics["fallback"] == "chunk_listing"
    assert result.metrics["fallback_reason"] == "empty_retrieval"
    assert result.chunks[0].source_id() == "file-1"


def test_file_center_retrieval_falls_back_to_document_chunks_on_http_error():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        seen.append(url)
        if url.endswith("/api/v1/retrieval"):
            raise httpx.ConnectError("retrieval connection dropped", request=request)
        if "/documents/doc-1/chunks" in url:
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "chunks": [
                            {
                                "id": "chunk-1",
                                "content": "supply chain maintenance contract scope and fee",
                                "document_id": "doc-1",
                                "dataset_id": "dataset-file",
                            }
                        ]
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "docs": [
                        {
                            "id": "doc-1",
                            "name": "contract.docx",
                            "meta_fields": {
                                "tenant_id": "1",
                                "project": "yanchang",
                                "knowledge_id": "yanchang_default_files",
                                "profile_key": "default",
                                "acl_scope": "project:yanchang;profile:default",
                                "source_id": "file-1",
                                "doc_version": "v1",
                                "sensitivity": "internal",
                                "data_scope_version": "v1",
                            },
                        }
                    ],
                    "total": 1,
                },
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = RagFlowProviderAdapter(_config(), client=client)
    ctx = _ctx(tenant_id="1")
    ctx.project = "yanchang"
    ctx.state["agent_profile"] = "yanchang"
    mapping = _file_center_mapping()

    result = asyncio.run(
        adapter.retrieve(
            RagRetrieveRequest(
                query="supply chain contract",
                knowledge_ids=("yanchang_default_files",),
                knowledge_mappings=(mapping,),
                metadata_filter=build_metadata_condition(ctx, mapping),
                score_threshold=0.0,
            ),
            ctx,
        )
    )
    asyncio.run(client.aclose())

    assert any(url.endswith("/api/v1/retrieval") for url in seen)
    assert any("/documents/doc-1/chunks" in url for url in seen)
    assert result.metrics["fallback"] == "chunk_listing"
    assert result.metrics["fallback_reason"] == "retrieval connection dropped"
    assert result.chunks[0].source_id() == "file-1"


def test_ragflow_endpoint_allowlist_fails_closed():
    adapter = RagFlowProviderAdapter(
        _config(base_url="http://evil.example", allowed_base_urls=("http://127.0.0.1:9380",))
    )

    with pytest.raises(RagProviderError) as exc:
        asyncio.run(
            adapter.retrieve(
                RagRetrieveRequest(
                    query="q",
                    knowledge_ids=("kb-biao",),
                    knowledge_mappings=(_mapping(),),
                    metadata_filter={},
                    score_threshold=0.0,
                ),
                _ctx(),
            )
        )

    assert exc.value.reason == "endpoint_not_allowlisted"
    assert "super-secret" not in exc.value.safe_detail


def test_ragflow_missing_api_key_fails_closed():
    adapter = RagFlowProviderAdapter(_config(api_key=""))

    with pytest.raises(RagProviderError) as exc:
        asyncio.run(
            adapter.retrieve(
                RagRetrieveRequest(
                    query="q",
                    knowledge_ids=("kb-biao",),
                    knowledge_mappings=(_mapping(),),
                    metadata_filter={},
                    score_threshold=0.0,
                ),
                _ctx(),
            )
        )

    assert exc.value.reason == "missing_api_key"
