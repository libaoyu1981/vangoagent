"""Fixture-only P26 traffic rollback proof."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime

from app.gateway.resource_scope import ResourceScope, ScopeLevel
from app.release.endpoint import StableEndpoint, TrafficTarget, VersionedTrafficPolicy
from app.release.manifest import Deployment, DeploymentManifest, EnvironmentBinding
from app.release.revision import ImmutableRevision, RevisionComponentRefs
from app.release.traffic_rollback import stop_new_traffic


def build_fixture_policy() -> VersionedTrafficPolicy:
    scope = ResourceScope(scope_level=ScopeLevel.AGENT, tenant_id="tenant-1", project_id="project-1", agent_id="agent-1", environment_id="env-1")
    revision = ImmutableRevision(
        revision_id="revision-canary",
        revision_version="v1",
        scope=scope,
        components=RevisionComponentRefs(
            prompt_version="prompt-v1",
            model_version="model-v1",
            tool_versions={"tool": "v1"},
            mcp_versions={"mcp": "v1"},
            skill_versions={"skill": "v1"},
            knowledge_snapshot="knowledge-snapshot-v1",
            memory_namespace="tenant-1/project-1/env-1/agent-1",
            policy_version="policy-v1",
        ),
        provenance={"fixture": "p26"},
        created_at=datetime.now(UTC),
    )
    manifest = DeploymentManifest(
        manifest_id="manifest-canary",
        revision=revision,
        binding=EnvironmentBinding(
            environment_id="env-1",
            secret_refs={"provider": "secretref://provider"},
            provider_endpoints={"model": "https://provider.example.invalid"},
            network_grants=("egress:model",),
            knowledge_snapshot="knowledge-snapshot-v1",
            memory_namespace="tenant-1/project-1/env-1/agent-1",
            dependency_versions={"runtime": "v1"},
        ),
        generated_at=datetime.now(UTC),
    )
    deployment = Deployment("deployment-canary", "v1", scope, manifest, "canary", datetime.now(UTC), bootstrap=False)
    endpoint = StableEndpoint("endpoint-canary", "v1", scope, "env-1", "signed", "local-fixture", {"rpm": 60}, "schema-v1", "sdk-v1")
    return VersionedTrafficPolicy(
        policy_id="traffic-canary",
        policy_version="v1",
        endpoint=endpoint,
        targets=(TrafficTarget(deployment=deployment, weight=100),),
        rollback_target_policy_id="traffic-bootstrap",
        fencing_token="fence-p26",
        if_match="etag-p26",
        idempotency_key="idem-p26",
        operation_ref="operation://p26-traffic",
        effect_ref="effect://p26-traffic",
        audit_ref="audit://p26-traffic",
        created_at=datetime.now(UTC),
    )


def build_rollback_preview() -> dict[str, object]:
    result = stop_new_traffic(
        operation_ref="operation://p26-rollback",
        previous_deployment_id="deployment-bootstrap",
        fencing_token="fence-p26",
        idempotency_key="idem-p26",
    )
    return {
        "traffic_rollback": result.public(),
        "production_canary_allowed": False,
        "rollback_reverses_effects_claim_allowed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build fixture-only P26 traffic rollback preview.")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.parse_args()
    print(json.dumps(build_rollback_preview(), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
