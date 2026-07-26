from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.gateway.dependency_facts import (
    DependencyFact,
    DependencyFactsError,
    DependencyFactsPolicy,
    DependencyFactState,
    DependencyKind,
    DependencyPolicySurface,
    optional_typed_unsupported,
)
from app.gateway.identity_context import (
    CapabilityGrant,
    CredentialType,
    IdentityContext,
    ProjectMembership,
    SubjectType,
    TenantMembership,
    TenantSource,
)
from app.gateway.resource_scope import QueryContext, ResourceDto, ResourceScope, ScopeLevel, VersionSelector
from app.gateway.stage1a_integration import (
    P15_STAGE1A_CONTRACT_VERSION,
    Stage1aContractRequest,
    Stage1aIntegrationProof,
    Stage1aSupportMatrix,
    no_v2_write_traffic_or_production_side_effects,
)
from app.observability.dependency_facts import metric_labels_for_fact, summarize_dependency_facts
from app.persistence.control_object_migration import MigrationFamily, reconcile_by_scoped_digest
from app.persistence.list_contract import ListEnvelope
from app.persistence.operation_repo import InMemoryOperationRepository, OperationRequest


ROOT = Path(__file__).resolve().parents[1]


def _identity(*, capabilities: tuple[str, ...] = ("content.reveal.request",)) -> IdentityContext:
    now = datetime.now(UTC)
    grants = tuple(CapabilityGrant(code=code, version="cap-v1") for code in capabilities)
    return IdentityContext(
        subject_id="user-a",
        subject_type=SubjectType.HUMAN,
        tenant_memberships=(
            TenantMembership(
                tenant_id="tenant-a",
                source=TenantSource.CLAIM,
                version="membership-v1",
                capabilities=grants,
            ),
        ),
        project_memberships=(
            ProjectMembership(
                tenant_id="tenant-a",
                project_id="project-a",
                version="membership-v1",
                capabilities=grants,
            ),
        ),
        role_capability_version="cap-v1",
        credential_type=CredentialType.BEARER_TOKEN,
        credential_id="cred-a",
        authn_assurance="aal1",
        session_id="session-a",
        issued_at=now,
        expires_at=now + timedelta(hours=1),
    )


def _scope() -> ResourceScope:
    return ResourceScope(
        scope_level=ScopeLevel.PROJECT,
        tenant_id="tenant-a",
        project_id="project-a",
        resource_type="content_ref",
        resource_id="content-ref-a",
    )


def test_p15_stage1a_contract_preserves_scope_id_version_and_trace() -> None:
    scope = _scope()
    selector = VersionSelector(as_of="2026-07-12T00:00:00Z")
    query = QueryContext.from_mapping({"filters": {"state": "ok"}, "sort": ["-created_at", "id"]}, allowed_filters={"state"})
    dto = ResourceDto(
        id="content-ref-a",
        version=3,
        resource_scope=scope,
        owner={"subject_id": "owner-a"},
        status="ready",
        allowed_actions=("content.reveal.request",),
        denied_actions={},
    )
    list_envelope = ListEnvelope(
        items=({"id": "row-a", "tenant_id": "tenant-a", "project_id": "project-a"},),
        next_cursor="opaque-cursor-token",
        has_more=True,
        as_of="2026-07-12T00:00:00+00:00",
        resource_scope=scope,
        sort=("-created_at", "id"),
        effective_filters={"state": "ok"},
        request_id="req-a",
    )

    result = Stage1aIntegrationProof().evaluate(
        Stage1aContractRequest(
            canonical_path="/v2/tenants/tenant-a/projects/project-a/content/content-ref-a:request-reveal",
            action_code="content.reveal.request",
            subject=_identity(),
            resource_scope=scope,
            object_scope=scope,
            version_selector=selector,
            query_context=query,
            request_id="req-a",
            trace_id="trace-a",
            resource_dto=dto,
            list_envelope=list_envelope,
        )
    )
    public = result.public()

    assert result.authorized is True
    assert public["contract_version"] == P15_STAGE1A_CONTRACT_VERSION
    assert public["resource_scope"]["tenant_id"] == "tenant-a"
    assert public["resource_scope"]["project_id"] == "project-a"
    assert public["version_selector"]["as_of"] == "2026-07-12T00:00:00Z"
    assert public["dto"]["list"]["next_cursor"] == "opaque-cursor-token"
    assert [step["step"] for step in public["scope_trace"]][-1] == "authorize(subject, action, resource, scope)"
    assert no_v2_write_traffic_or_production_side_effects(result) is True


def test_p15_stage1a_contract_returns_rfc7807_typed_error_without_payload_read() -> None:
    result = Stage1aIntegrationProof().evaluate(
        Stage1aContractRequest(
            canonical_path="/v2/tenants/tenant-a/projects/project-a/content/content-ref-a:request-reveal",
            action_code="content.reveal.request",
            subject=_identity(capabilities=()),
            resource_scope=_scope(),
            object_scope=_scope(),
            version_selector=VersionSelector(),
            query_context=QueryContext(),
            request_id="req-denied",
            trace_id="trace-denied",
        )
    )

    assert result.authorized is False
    assert result.problem is not None
    assert result.problem["type"] == "about:blank"
    assert result.problem["status"] == 403
    assert result.problem["request_id"] == "req-denied"


def test_p15_operation_replay_and_migration_report_are_dto_only() -> None:
    scope = _scope()
    repo = InMemoryOperationRepository()
    operation, replay = repo.create_or_replay(
        OperationRequest(
            subject_id="user-a",
            credential_or_capability_version="cap-v1",
            action_code="content.reveal.request",
            resource_scope=scope,
            resource_type="content_ref",
            resource_id="content-ref-a",
            body_digest="body-digest",
            query_digest="query-digest",
            if_match=None,
            idempotency_key="idem-a",
        )
    )
    assert replay is None
    _, replay = repo.create_or_replay(
        OperationRequest(
            subject_id="user-a",
            credential_or_capability_version="cap-v1",
            action_code="content.reveal.request",
            resource_scope=scope,
            resource_type="content_ref",
            resource_id="content-ref-a",
            body_digest="body-digest",
            query_digest="query-digest",
            if_match=None,
            idempotency_key="idem-a",
        )
    )
    migration = reconcile_by_scoped_digest(family=MigrationFamily.APPROVAL, source=(), target=())

    result = Stage1aIntegrationProof().evaluate(
        Stage1aContractRequest(
            canonical_path="/v2/tenants/tenant-a/projects/project-a/content/content-ref-a:request-reveal",
            action_code="content.reveal.request",
            subject=_identity(),
            resource_scope=scope,
            object_scope=scope,
            version_selector=VersionSelector(),
            query_context=QueryContext(),
            request_id="req-op",
            trace_id="trace-op",
            operation_replay=replay,
            migration_report=migration,
        )
    )

    assert result.dto is not None
    assert result.dto["operation replay"]["operation"]["operation_id"] == operation.operation_id
    assert result.dto["migration"]["write_performed"] is False


def _fact(*, state: DependencyFactState, mandatory: bool = True, as_of: str | None = None) -> DependencyFact:
    return DependencyFact(
        fact_id=f"fact-{state.value}",
        kind=DependencyKind.REPOSITORY_CAPABILITY,
        resource_scope=_scope(),
        state=state,
        source="p15-test",
        as_of=as_of or datetime.now(UTC).isoformat(),
        coverage={"covered": 1, "total": 1, "complete": True},
        freshness_seconds=300,
        mandatory=mandatory,
        detail={"summary": "safe"},
    )


def test_p15_dependency_facts_policy_separates_health_ready_doctor_and_release_gate() -> None:
    facts = (_fact(state=DependencyFactState.OK), _fact(state=DependencyFactState.PARTIAL))
    policy = DependencyFactsPolicy()

    health = policy.evaluate(facts, surface=DependencyPolicySurface.HEALTH)
    ready = policy.evaluate(facts, surface=DependencyPolicySurface.READY)
    release = policy.evaluate(facts, surface=DependencyPolicySurface.RELEASE_GATE)

    assert health == {"surface": "/health", "status": "live", "dependency_detail_included": False}
    assert ready["ready"] is False
    assert release["release_allowed"] is False
    with pytest.raises(DependencyFactsError, match="operator authorization"):
        policy.evaluate(facts, surface=DependencyPolicySurface.DOCTOR, authorized_operator=False)
    assert policy.evaluate(facts, surface=DependencyPolicySurface.DOCTOR, authorized_operator=True)["authorized"] is True


def test_p15_dependency_facts_optional_unsupported_is_typed_and_not_silent_fallback() -> None:
    fact = optional_typed_unsupported(
        fact_id="optional-client",
        kind=DependencyKind.GENERATED_CLIENT,
        scope=_scope(),
        source="p15-test",
        as_of=datetime.now(UTC).isoformat(),
    )
    ready = DependencyFactsPolicy().evaluate((fact,), surface=DependencyPolicySurface.READY)

    assert fact.state == DependencyFactState.UNSUPPORTED
    assert ready["ready"] is True
    assert ready["typed_unsupported"] is True


def test_p15_dependency_fact_detail_rejects_sensitive_labels_and_metrics_are_low_cardinality() -> None:
    with pytest.raises(DependencyFactsError):
        DependencyFact(
            fact_id="bad",
            kind=DependencyKind.REGISTRY,
            resource_scope=_scope(),
            state=DependencyFactState.OK,
            source="p15-test",
            as_of=datetime.now(UTC).isoformat(),
            coverage={"complete": True},
            freshness_seconds=300,
            mandatory=True,
            detail={"tenant_id": "tenant-a"},
        )
    fact = _fact(state=DependencyFactState.OK)
    labels = metric_labels_for_fact(fact)
    metrics = summarize_dependency_facts((fact,))

    assert "tenant_id" not in labels
    assert labels["kind"] == "repository_capability"
    assert metrics.coverage_ratio == 1.0
    assert metrics.coverage_state == "measured"


def test_p15_dependency_metrics_report_unknown_coverage_as_none_not_zero() -> None:
    metrics = summarize_dependency_facts(())

    assert metrics.fact_count == 0
    assert metrics.coverage_ratio is None
    assert metrics.coverage_state == "unknown"
    assert metrics.public()["coverage_ratio"] is None
    assert metrics.public()["coverage_state"] == "unknown"


def test_p15_support_matrix_keeps_p16_registry_ui_forbidden_until_next_gate() -> None:
    matrix = Stage1aSupportMatrix().public()

    assert "P16 Registry UI" not in matrix["p16_consumable_interfaces"]
    assert any("Dependency Facts collector runtime" in item for item in matrix["p16_forbidden_interfaces"])


def test_p15_generated_client_boundary_file_exists_without_ui_wiring() -> None:
    generated = ROOT / "web" / "apps" / "web-antd" / "src" / "api" / "superagent" / "controlV2Generated.ts"
    text = generated.read_text(encoding="utf-8")

    assert "generated client boundary" in text
    assert "passThroughCursor" in text
    assert "isRfc7807Problem" in text
    assert "Control UI" in text
