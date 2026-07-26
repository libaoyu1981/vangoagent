from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.gateway.action_registry import ActionDefinition, ActionRegistry, RiskClass, SideEffectClass
from app.gateway.authorization import AuthorizationService
from app.gateway.identity_context import (
    CapabilityGrant,
    CredentialType,
    IdentityContext,
    ProjectMembership,
    SubjectType,
    TenantMembership,
    TenantSource,
)
from app.gateway.resource_scope import EnvironmentMode, ResourceScope, ScopeLevel
from app.persistence.capabilities import (
    RepositoryBackend,
    RepositoryCapability,
    RepositoryCapabilityError,
    cursor_manifest,
)
from app.persistence.cursor import CursorCodec, CursorError
from app.persistence.list_contract import ListRequest
from app.persistence.repository_contract import FixedWindowListAdapter, InMemoryCursorRepository


def _scope(*, tenant_id: str = "tenant-a", project_id: str = "project-biao") -> ResourceScope:
    return ResourceScope(
        scope_level=ScopeLevel.PROJECT,
        tenant_id=tenant_id,
        project_id=project_id,
        resource_type="run",
    )


def _request(
    *,
    scope: ResourceScope | None = None,
    filters: dict | None = None,
    sort: tuple[str, ...] = ("-created_at", "id"),
    limit: int = 2,
    cursor: str | None = None,
) -> ListRequest:
    return ListRequest(
        subject_id="user-1",
        credential_or_capability_version="cap-v1",
        resource_scope=scope or _scope(),
        effective_filters=filters or {"status": "succeeded"},
        sort=sort,
        limit=limit,
        cursor=cursor,
        request_id="req-1",
        as_of="2030-01-01T00:00:00+00:00",
    )


def _items() -> tuple[dict, ...]:
    return (
        {
            "id": "run-b",
            "resource_id": "run-b",
            "tenant_id": "tenant-a",
            "project_id": "project-biao",
            "resource_type": "run",
            "created_at": "2026-07-12T10:01:00+00:00",
            "status": "succeeded",
        },
        {
            "id": "run-a",
            "resource_id": "run-a",
            "tenant_id": "tenant-a",
            "project_id": "project-biao",
            "resource_type": "run",
            "created_at": "2026-07-12T10:00:00+00:00",
            "status": "succeeded",
        },
        {
            "id": "run-c",
            "resource_id": "run-c",
            "tenant_id": "tenant-a",
            "project_id": "project-biao",
            "resource_type": "run",
            "created_at": "2026-07-12T10:00:00+00:00",
            "status": "succeeded",
        },
        {
            "id": "run-other-tenant",
            "resource_id": "run-other-tenant",
            "tenant_id": "tenant-z",
            "project_id": "project-biao",
            "resource_type": "run",
            "created_at": "2026-07-12T10:03:00+00:00",
            "status": "succeeded",
        },
        {
            "id": "run-failed",
            "resource_id": "run-failed",
            "tenant_id": "tenant-a",
            "project_id": "project-biao",
            "resource_type": "run",
            "created_at": "2026-07-12T10:04:00+00:00",
            "status": "failed",
        },
    )


def _codec(ttl: timedelta = timedelta(minutes=15)) -> CursorCodec:
    return CursorCodec("p11-test-signing-key", ttl=ttl)


def test_cursor_is_mac_signed_and_bound_to_subject_scope_filter_sort_and_ttl() -> None:
    codec = _codec(ttl=timedelta(seconds=5))
    req = _request()
    issued_at = datetime(2026, 7, 12, 10, 0, tzinfo=UTC)
    binding = codec.new_binding(
        subject_id=req.subject_id,
        credential_or_capability_version=req.credential_or_capability_version,
        resource_scope=req.resource_scope,
        effective_filter_digest=req.filter_digest,
        sort=req.sort,
        as_of=req.as_of or issued_at.isoformat(),
        tie_breaker='[["created_at","2026-07-12T10:00:00+00:00"],["id","run-a"]]',
        now=issued_at,
    )
    token = codec.encode(binding)

    decoded = codec.decode_and_validate(
        token,
        expected_subject_id=req.subject_id,
        expected_credential_or_capability_version=req.credential_or_capability_version,
        expected_resource_scope=req.resource_scope,
        expected_effective_filter_digest=req.filter_digest,
        expected_sort=req.sort,
        now=issued_at + timedelta(seconds=1),
    )
    assert decoded.tie_breaker == binding.tie_breaker

    prefix, payload, signature = token.split(".")
    tampered_signature = ("A" if signature[-1] != "A" else "B")
    with pytest.raises(CursorError) as tampered:
        codec.decode(f"{prefix}.{payload}.{signature[:-1]}{tampered_signature}")
    assert tampered.value.code == "CURSOR_TAMPERED"

    with pytest.raises(CursorError) as subject_mismatch:
        codec.decode_and_validate(
            token,
            expected_subject_id="user-2",
            expected_credential_or_capability_version=req.credential_or_capability_version,
            expected_resource_scope=req.resource_scope,
            expected_effective_filter_digest=req.filter_digest,
            expected_sort=req.sort,
            now=issued_at + timedelta(seconds=1),
        )
    assert subject_mismatch.value.code == "CURSOR_SUBJECT_MISMATCH"

    with pytest.raises(CursorError) as scope_mismatch:
        codec.decode_and_validate(
            token,
            expected_subject_id=req.subject_id,
            expected_credential_or_capability_version=req.credential_or_capability_version,
            expected_resource_scope=_scope(project_id="project-other"),
            expected_effective_filter_digest=req.filter_digest,
            expected_sort=req.sort,
            now=issued_at + timedelta(seconds=1),
        )
    assert scope_mismatch.value.code == "CURSOR_SCOPE_MISMATCH"

    with pytest.raises(CursorError) as filter_mismatch:
        codec.decode_and_validate(
            token,
            expected_subject_id=req.subject_id,
            expected_credential_or_capability_version=req.credential_or_capability_version,
            expected_resource_scope=req.resource_scope,
            expected_effective_filter_digest="different-filter-digest",
            expected_sort=req.sort,
            now=issued_at + timedelta(seconds=1),
        )
    assert filter_mismatch.value.code == "CURSOR_FILTER_MISMATCH"

    with pytest.raises(CursorError) as sort_mismatch:
        codec.decode_and_validate(
            token,
            expected_subject_id=req.subject_id,
            expected_credential_or_capability_version=req.credential_or_capability_version,
            expected_resource_scope=req.resource_scope,
            expected_effective_filter_digest=req.filter_digest,
            expected_sort=("id",),
            now=issued_at + timedelta(seconds=1),
        )
    assert sort_mismatch.value.code == "CURSOR_SORT_MISMATCH"

    with pytest.raises(CursorError) as expired:
        codec.decode_and_validate(
            token,
            expected_subject_id=req.subject_id,
            expected_credential_or_capability_version=req.credential_or_capability_version,
            expected_resource_scope=req.resource_scope,
            expected_effective_filter_digest=req.filter_digest,
            expected_sort=req.sort,
            now=issued_at + timedelta(seconds=6),
        )
    assert expired.value.code == "CURSOR_EXPIRED"


def test_capability_manifest_blocks_mandatory_and_returns_501_for_optional() -> None:
    manifest = cursor_manifest(backend_id="pg-main", backend=RepositoryBackend.PG)

    with pytest.raises(RepositoryCapabilityError) as mandatory:
        manifest.assert_startup_ready((RepositoryCapability.CURSOR_LIST,))
    assert mandatory.value.status_code == 503
    assert mandatory.value.code == "MANDATORY_REPOSITORY_CAPABILITY_MISSING"

    with pytest.raises(RepositoryCapabilityError) as optional:
        manifest.require_optional(RepositoryCapability.BULK_READ, (), request_id="req-optional")
    public = optional.value.public()
    assert public["status"] == 501
    assert public["backend"] == "pg-main"
    assert public["request_id"] == "req-optional"
    assert "postgresql://" not in str(public).lower()


def test_sqlite_pg_and_dual_contract_suite_return_same_stable_pages_and_scope() -> None:
    codec = _codec()
    repositories = [
        InMemoryCursorRepository.build(backend=backend, backend_id=f"{backend.value}-proof", items=_items(), cursor_codec=codec)
        for backend in (RepositoryBackend.SQLITE, RepositoryBackend.PG, RepositoryBackend.DUAL)
    ]
    req = _request(limit=2)

    pages = [repo.list_page(req).public() for repo in repositories]

    assert [[item["id"] for item in page["items"]] for page in pages] == [
        ["run-b", "run-a"],
        ["run-b", "run-a"],
        ["run-b", "run-a"],
    ]
    assert all(page["has_more"] is True for page in pages)
    assert all(page["resource_scope"]["tenant_id"] == "tenant-a" for page in pages)
    assert "run-other-tenant" not in {item["id"] for page in pages for item in page["items"]}

    second_page = repositories[0].list_page(_request(limit=2, cursor=pages[0]["next_cursor"])).public()
    assert [item["id"] for item in second_page["items"]] == ["run-c"]
    assert second_page["has_more"] is False


def test_dual_manifest_exposes_read_source_lag_and_degraded_without_fallback() -> None:
    repo = InMemoryCursorRepository.build(
        backend=RepositoryBackend.DUAL,
        backend_id="dual-proof",
        items=_items(),
        cursor_codec=_codec(),
        read_source="primary_sqlite",
        degraded=True,
        lag_ms=250,
        diff_count=2,
    )

    public = repo.manifest.public()

    assert public["backend"] == "dual"
    assert public["read_source"] == "primary_sqlite"
    assert public["degraded"] is True
    assert public["lag_ms"] == 250
    assert public["diff_count"] == 2


def test_fixed_window_adapter_does_not_pretend_to_be_cursor_pagination() -> None:
    adapter = FixedWindowListAdapter(items=_items())
    public = adapter.list_window(_request(limit=1)).public()

    assert "next_cursor" not in public
    assert public["cursor_approved"] is False
    assert public["window_limit"] == 1
    assert public["window_order"] == "seq_asc"
    assert public["truncated"] is True


def test_run_event_authorization_happens_before_cursor_read() -> None:
    now = datetime(2026, 7, 12, tzinfo=UTC)
    grants = (CapabilityGrant(code="run.events.read", version="cap-v1"),)
    subject = IdentityContext(
        subject_id="user-1",
        subject_type=SubjectType.HUMAN,
        tenant_memberships=(
            TenantMembership(
                tenant_id="tenant-a",
                source=TenantSource.CLAIM,
                version="m-v1",
                capabilities=grants,
            ),
        ),
        project_memberships=(
            ProjectMembership(
                tenant_id="tenant-a",
                project_id="project-biao",
                version="m-v1",
                capabilities=grants,
            ),
        ),
        role_capability_version="cap-v1",
        credential_type=CredentialType.BEARER_TOKEN,
        credential_id="cred-1",
        authn_assurance="aal1",
        session_id="session-1",
        issued_at=now,
        expires_at=now + timedelta(hours=1),
    )
    registry = ActionRegistry(
        (
            ActionDefinition(
                code="run.events.read",
                command="read-events",
                risk=RiskClass.R0,
                resource_type="run",
                scope_level=ScopeLevel.PROJECT,
                required_capabilities=("run.events.read",),
                side_effect=SideEffectClass.READ,
                environment_mode=EnvironmentMode.NONE,
            ),
        )
    )
    service = AuthorizationService(registry)
    cursor_reads: list[str] = []

    decision = service.authorize_before_read(
        subject,
        "run.events.read",
        _scope(project_id="project-other"),
        lambda: cursor_reads.append("cursor-read") or _scope(project_id="project-other"),
        now=now,
    )

    assert decision.allowed is False
    assert decision.reason_code == "PROJECT_FORBIDDEN"
    assert cursor_reads == []
