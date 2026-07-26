from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime

import pytest

from app.gateway.resource_scope import ResourceScope, ScopeContractError, ScopeLevel, VersionSelector
from app.gateway.release import ReleaseProofService
from app.persistence.deployment_repo import InMemoryDeploymentRepository
from app.persistence.endpoint_repo import InMemoryEndpointRepository
from app.persistence.revision_repo import InMemoryRevisionRepository
from app.persistence.traffic_policy_repo import InMemoryTrafficPolicyRepository
from app.release.endpoint import (
    CONTROL_V2_RELEASE_ENABLED,
    P26_CANARY_CONSUMPTION_ALLOWED,
    PRODUCTION_ENDPOINT_CUTOVER_ALLOWED,
    StableEndpoint,
    TrafficTarget,
    VersionedTrafficPolicy,
)
from app.release.manifest import Deployment, DeploymentManifest, EnvironmentBinding
from app.release.revision import ReleaseDraft, RevisionComponentRefs, diff_revisions
from app.release.selector import DrainPolicy, pin_session, validate_release_selector
from app.runtime.traffic_policy import rollback_target, select_target


def _scope(project: str = "project-1", *, environment: str = "env-1") -> ResourceScope:
    return ResourceScope(
        scope_level=ScopeLevel.AGENT,
        tenant_id="tenant-1",
        project_id=project,
        agent_id="agent-1",
        environment_id=environment,
    )


def _components(model: str = "model-v1") -> RevisionComponentRefs:
    return RevisionComponentRefs(
        prompt_version="prompt-v1",
        model_version=model,
        tool_versions={"tool": "v1"},
        mcp_versions={"mcp": "v1"},
        skill_versions={"skill": "v1"},
        knowledge_snapshot="knowledge-snapshot-v1",
        memory_namespace="tenant-1/project-1/env-1/agent-1",
        policy_version="policy-v1",
    )


def _revision(model: str = "model-v1"):
    return ReleaseDraft(
        draft_id="draft-1",
        scope=_scope(),
        components=_components(model),
        author="tester",
        created_at=datetime.now(UTC),
        provenance={"legacy_profile_mapping": "profile-1"},
    ).publish(revision_id="revision-1", revision_version="v1", ticket="REL-1")


def _binding(**overrides: object) -> EnvironmentBinding:
    values = {
        "environment_id": "env-1",
        "secret_refs": {"provider": "secretref://provider"},
        "provider_endpoints": {"model": "https://provider.example.invalid"},
        "network_grants": ("egress:model",),
        "knowledge_snapshot": "knowledge-snapshot-v1",
        "memory_namespace": "tenant-1/project-1/env-1/agent-1",
        "dependency_versions": {"runtime": "v1"},
    }
    values.update(overrides)
    return EnvironmentBinding(**values)


def _deployment(*, deployment_id: str = "deployment-1", revision=None) -> Deployment:
    revision = revision or _revision()
    manifest = DeploymentManifest(
        manifest_id=f"manifest-{deployment_id}",
        revision=revision,
        binding=_binding(),
        generated_at=datetime.now(UTC),
    )
    return Deployment(
        deployment_id=deployment_id,
        deployment_version="v1",
        scope=revision.scope,
        manifest=manifest,
        status="bootstrap_preview",
        created_at=datetime.now(UTC),
        bootstrap=True,
    )


def _endpoint() -> StableEndpoint:
    return StableEndpoint(
        endpoint_id="endpoint-1",
        endpoint_version="v1",
        scope=_scope(),
        environment_id="env-1",
        authentication="signed",
        region="local-fixture",
        rate_quota={"rpm": 60},
        schema_contract="schema-v1",
        sdk_contract="sdk-v1",
    )


def _policy(*, targets: tuple[TrafficTarget, ...] | None = None) -> VersionedTrafficPolicy:
    deployment = _deployment()
    return VersionedTrafficPolicy(
        policy_id="policy-1",
        policy_version="v1",
        endpoint=_endpoint(),
        targets=targets or (TrafficTarget(deployment=deployment, weight=100),),
        rollback_target_policy_id="policy-bootstrap",
        fencing_token="fence-1",
        if_match="etag-1",
        idempotency_key="idem-1",
        operation_ref="operation://p25",
        effect_ref="effect://p25",
        audit_ref="audit://p25",
        created_at=datetime.now(UTC),
    )


def test_revision_is_immutable_and_has_stable_checksum_diff_and_provenance() -> None:
    revision = _revision()
    same_revision = _revision()
    changed_revision = _revision("model-v2")

    assert revision.public()["immutable"] is True
    assert revision.checksum == same_revision.checksum
    assert revision.provenance["ticket"] == "REL-1"
    assert diff_revisions(revision, changed_revision) == {"model_version": ("model-v1", "model-v2")}
    with pytest.raises(FrozenInstanceError):
        revision.revision_version = "v2"  # type: ignore[misc]


def test_manifest_fails_closed_when_secret_provider_or_network_is_missing() -> None:
    revision = _revision()
    with pytest.raises(ValueError, match="SecretRef_missing_fail_close"):
        DeploymentManifest("manifest-1", revision, _binding(secret_refs={}), datetime.now(UTC))
    with pytest.raises(ValueError, match="provider_endpoint_missing_fail_close"):
        DeploymentManifest("manifest-1", revision, _binding(provider_endpoints={}), datetime.now(UTC))
    with pytest.raises(ValueError, match="network_grant_missing_fail_close"):
        DeploymentManifest("manifest-1", revision, _binding(network_grants=()), datetime.now(UTC))


def test_stable_endpoint_is_not_bound_to_single_revision_and_policy_requires_fencing_contract() -> None:
    endpoint = _endpoint()
    public_endpoint = endpoint.public()
    assert public_endpoint["bound_to_single_revision"] is False

    with pytest.raises(ValueError, match="traffic_policy_weights_must_sum_to_100"):
        _policy(targets=(TrafficTarget(deployment=_deployment(), weight=90),))
    with pytest.raises(ValueError, match="traffic_policy_requires_fencing"):
        VersionedTrafficPolicy(
            policy_id="policy-2",
            policy_version="v1",
            endpoint=endpoint,
            targets=(TrafficTarget(deployment=_deployment(), weight=100),),
            rollback_target_policy_id="policy-bootstrap",
            fencing_token="",
            if_match="etag-1",
            idempotency_key="idem-1",
            operation_ref="operation://p25",
            effect_ref="effect://p25",
            audit_ref="audit://p25",
            created_at=datetime.now(UTC),
        )


def test_version_selector_conflict_fails_closed_with_409() -> None:
    policy = _policy()
    with pytest.raises(ScopeContractError) as exc:
        validate_release_selector(
            selector=VersionSelector(endpoint_id="endpoint-other"),
            endpoint=policy.endpoint,
            policy=policy,
        )
    assert exc.value.code == "VERSION_SELECTOR_CONFLICT"
    assert exc.value.status_code == 409


def test_session_stickiness_prevents_in_flight_revision_switch() -> None:
    policy = _policy()
    pin = pin_session(session_id="session-1", policy=policy, drain_policy=DrainPolicy.OLD_VERSION_COMPLETE)

    pin.assert_not_switched(deployment_id="deployment-1", revision_id="revision-1")
    with pytest.raises(ValueError, match="in_flight_session_must_not_switch"):
        pin.assert_not_switched(deployment_id="deployment-2", revision_id="revision-2")
    assert pin.public()["drain_policy"] == "old-version-complete"


def test_repository_proofs_are_scope_bound() -> None:
    revision = _revision()
    deployment = _deployment(revision=revision)
    endpoint = _endpoint()
    policy = _policy()
    wrong_scope = _scope(project="project-2")

    revision_repo = InMemoryRevisionRepository()
    revision_repo.put(revision)
    assert revision_repo.get("revision-1", "v1", scope=_scope()).checksum == revision.checksum
    with pytest.raises(ScopeContractError):
        revision_repo.get("revision-1", "v1", scope=wrong_scope)

    deployment_repo = InMemoryDeploymentRepository()
    deployment_repo.put(deployment)
    with pytest.raises(ScopeContractError):
        deployment_repo.get("deployment-1", "v1", scope=wrong_scope)

    endpoint_repo = InMemoryEndpointRepository()
    endpoint_repo.put(endpoint)
    with pytest.raises(ScopeContractError):
        endpoint_repo.get("endpoint-1", "v1", scope=wrong_scope)

    policy_repo = InMemoryTrafficPolicyRepository()
    policy_repo.put(policy)
    with pytest.raises(ScopeContractError):
        policy_repo.get("policy-1", "v1", scope=wrong_scope)


def test_traffic_policy_preview_and_rollback_keep_release_closed() -> None:
    policy = _policy()
    service = ReleaseProofService(policy)

    selected = select_target(policy, session_key="session-1")
    assert selected.deployment.deployment_id == "deployment-1"
    assert service.preview_select(session_key="session-1")["control_v2_release_enabled"] is False
    rollback = rollback_target(policy)
    assert rollback["does_not_undo_external_effects"] is True
    assert rollback["control_v2_release_enabled"] is False
    assert rollback["production_endpoint_cutover_allowed"] is False
    assert rollback["p26_canary_consumption_allowed"] is False
    assert CONTROL_V2_RELEASE_ENABLED is False
    assert PRODUCTION_ENDPOINT_CUTOVER_ALLOWED is False
    assert P26_CANARY_CONSUMPTION_ALLOWED is False
