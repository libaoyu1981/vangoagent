"""Fixture-only P27 Operate aggregate proof."""

from __future__ import annotations

import argparse
import json

from app.gateway.operate import OperateProofService
from app.operate.contracts import DataState, OperateScope, OperateScopeLevel, SourceStamp
from app.operate.fleet import AssetKind, FleetAsset, FleetInventory
from app.operate.overview import OperateMetric, OperateOverview
from app.operate.showback import ShowbackRecord


def build_operate_proof() -> dict[str, object]:
    scope = OperateScope(
        scope_level=OperateScopeLevel.TENANT,
        tenant_id="tenant-1",
        project_ids=("project-1", "project-2"),
        capability="tenant.operate.read",
        data_classification="metadata_only",
    )
    stamp = SourceStamp("1h", "2026-07-12T08:00:00Z", 0.8, "2026-07-12T07:59:00Z", "p21-read-model", DataState.PARTIAL)
    overview = OperateOverview(
        scope=scope,
        metrics=(
            OperateMetric("health", None, "state", stamp),
            OperateMetric("SLO", 0.99, "ratio", stamp),
            OperateMetric("cost", None, "USD", stamp),
            OperateMetric("alerts", 2, "count", stamp),
            OperateMetric("risk", 1, "count", stamp),
        ),
        release_summary_state="available_additive",
    )
    asset = FleetAsset(
        asset_id="asset-1",
        kind=AssetKind.AGENT,
        owner="owner-1",
        scope=scope,
        environment_mode="binding_required",
        binding="binding-v1",
        version="v1",
        status="active",
        risk="R1",
        classification="metadata_only",
        dependency="dep-v1",
        last_used="2026-07-12T07:58:00Z",
        allowed_actions=("operate.asset.read",),
        private_provider_id="provider-private",
        secret_ref="secretref://provider",
        internal_endpoint="http://internal.invalid",
        private_dataset_document_index_id="dataset-private",
    )
    fleet = FleetInventory(scope=scope, stamp=stamp, assets=(asset,), limit=50, has_more=False)
    showback = ShowbackRecord(
        scope=scope,
        tenant_id="tenant-1",
        project_id="project-1",
        agent_id="agent-1",
        revision_id="revision-1",
        endpoint_id="endpoint-1",
        model="model-1",
        price_catalog="catalog-1",
        price_version="price-v1",
        currency="USD",
        exchange_date="2026-07-12",
        budget=100.0,
        forecast=None,
        anomaly="partial_attribution",
        concurrency=2,
        rate_quota="60rpm",
        stamp=stamp,
    )
    service = OperateProofService(overview=overview, fleet=fleet, showback=(showback,))
    return {
        "overview": service.overview_public(),
        "fleet": service.fleet_public(),
        "showback": service.showback_public(),
        "drilldown": service.drilldown_public(),
        "project page platform totals=0": True,
        "platform_route_allowed": False,
        "cross_tenant_operate_allowed": False,
        "cost_quota_authoritative": False,
        "r3_r4_platform_actions_allowed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build fixture-only P27 Operate aggregate proof.")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.parse_args()
    print(json.dumps(build_operate_proof(), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
