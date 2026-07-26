"""Read-only P25 Traffic Policy selection and rollback helper.

This helper does not probe production Endpoint, does not mutate traffic and
does not claim rollback reverses external side effects.
"""

from __future__ import annotations

import argparse
import json

from app.runtime.traffic_policy import rollback_target, select_target
from scripts.p25_bootstrap_deployment import build_bootstrap_preview
from app.release.endpoint import StableEndpoint, TrafficTarget, VersionedTrafficPolicy
from app.release.manifest import Deployment, DeploymentManifest, EnvironmentBinding
from app.release.revision import ImmutableRevision, RevisionComponentRefs
from app.gateway.resource_scope import ResourceScope, ScopeLevel
from datetime import UTC, datetime


def build_probe_result() -> dict[str, object]:
    # Rebuild minimal typed objects for deterministic selection proof.
    scope = ResourceScope(scope_level=ScopeLevel.AGENT, tenant_id="tenant-1", project_id="project-1", agent_id="agent-1", environment_id="env-1")
    revision = ImmutableRevision(
        revision_id="revision-bootstrap",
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
        provenance={"legacy_profile_mapping": "profile-1"},
        created_at=datetime.now(UTC),
    )
    manifest = DeploymentManifest(
        manifest_id="manifest-bootstrap",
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
    deployment = Deployment("deployment-bootstrap", "v1", scope, manifest, "bootstrap_preview", datetime.now(UTC), bootstrap=True)
    endpoint = StableEndpoint("endpoint-bootstrap", "v1", scope, "env-1", "signed", "local-fixture", {"rpm": 60}, "schema-v1", "sdk-v1")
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
    selected = select_target(policy, session_key="session-1")
    return {
        "selected": selected.public(),
        "rollback": rollback_target(policy),
        "bootstrap_preview_digest": build_bootstrap_preview()["traffic_policy"]["policy_id"],
        "production_probe_executed": False,
        "external_effect_reversed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe P25 fixture Traffic Policy selection.")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.parse_args()
    print(json.dumps(build_probe_result(), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
