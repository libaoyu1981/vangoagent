"""Read-only P25 bootstrap Deployment preview helper.

This helper builds fixture bootstrap Revision/Deployment/Endpoint/100%
Traffic Policy data.  It does not mutate active profile/config, does not
enable control_v2_release and does not cut over production Endpoint traffic.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime

from app.gateway.resource_scope import ResourceScope, ScopeLevel
from app.release.endpoint import StableEndpoint, TrafficTarget, VersionedTrafficPolicy
from app.release.manifest import Deployment, DeploymentManifest, EnvironmentBinding
from app.release.revision import ReleaseDraft, RevisionComponentRefs


def build_bootstrap_preview() -> dict[str, object]:
    scope = ResourceScope(scope_level=ScopeLevel.AGENT, tenant_id="tenant-1", project_id="project-1", agent_id="agent-1", environment_id="env-1")
    components = RevisionComponentRefs(
        prompt_version="prompt-v1",
        model_version="model-v1",
        tool_versions={"tool": "v1"},
        mcp_versions={"mcp": "v1"},
        skill_versions={"skill": "v1"},
        knowledge_snapshot="knowledge-snapshot-v1",
        memory_namespace="tenant-1/project-1/env-1/agent-1",
        policy_version="policy-v1",
    )
    revision = ReleaseDraft(
        draft_id="draft-bootstrap",
        scope=scope,
        components=components,
        author="bootstrap",
        created_at=datetime.now(UTC),
        provenance={"legacy_profile_mapping": "profile-1"},
    ).publish(revision_id="revision-bootstrap", revision_version="v1", ticket="BOOTSTRAP-1")
    binding = EnvironmentBinding(
        environment_id="env-1",
        secret_refs={"provider": "secretref://provider"},
        provider_endpoints={"model": "https://provider.example.invalid"},
        network_grants=("egress:model",),
        knowledge_snapshot="knowledge-snapshot-v1",
        memory_namespace="tenant-1/project-1/env-1/agent-1",
        dependency_versions={"runtime": "v1"},
    )
    manifest = DeploymentManifest(manifest_id="manifest-bootstrap", revision=revision, binding=binding, generated_at=datetime.now(UTC))
    deployment = Deployment(
        deployment_id="deployment-bootstrap",
        deployment_version="v1",
        scope=scope,
        manifest=manifest,
        status="bootstrap_preview",
        created_at=datetime.now(UTC),
        bootstrap=True,
    )
    endpoint = StableEndpoint(
        endpoint_id="endpoint-bootstrap",
        endpoint_version="v1",
        scope=scope,
        environment_id="env-1",
        authentication="signed",
        region="local-fixture",
        rate_quota={"rpm": 60},
        schema_contract="schema-v1",
        sdk_contract="sdk-v1",
    )
    policy = VersionedTrafficPolicy(
        policy_id="traffic-bootstrap",
        policy_version="v1",
        endpoint=endpoint,
        targets=(TrafficTarget(deployment=deployment, weight=100),),
        rollback_target_policy_id="traffic-bootstrap",
        fencing_token="fence-1",
        if_match="etag-1",
        idempotency_key="idem-1",
        operation_ref="operation://bootstrap",
        effect_ref="effect://none",
        audit_ref="audit://bootstrap",
        created_at=datetime.now(UTC),
    )
    return {
        "revision": revision.public(),
        "deployment": deployment.public(),
        "endpoint": endpoint.public(),
        "traffic_policy": policy.public(),
        "active_profile_mutated": False,
        "control_v2_release_enabled": False,
        "production_endpoint_cutover_allowed": False,
        "content_included": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a P25 bootstrap deployment preview fixture.")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.parse_args()
    print(json.dumps(build_bootstrap_preview(), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
