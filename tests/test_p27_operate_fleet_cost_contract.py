from __future__ import annotations

import pytest

from app.gateway.operate import OperateProofService
from app.operate.contracts import (
    COST_QUOTA_AUTHORITATIVE,
    CROSS_TENANT_OPERATE_ALLOWED,
    PLATFORM_ROUTE_ALLOWED,
    R3_R4_PLATFORM_ACTIONS_ALLOWED,
    DataState,
    OperateScope,
    OperateScopeLevel,
    SourceStamp,
)
from app.operate.fleet import AssetKind, FleetAsset, FleetInventory
from app.operate.overview import OperateMetric, OperateOverview
from app.operate.showback import DrilldownLink, ShowbackRecord
from app.persistence.fleet_inventory_repo import InMemoryFleetInventoryRepository
from app.persistence.operate_read_model_repo import InMemoryOperateReadModelRepository
from app.persistence.showback_repo import InMemoryShowbackRepository
from scripts.p27_operate_aggregate import build_operate_proof


def _scope() -> OperateScope:
    return OperateScope(
        scope_level=OperateScopeLevel.TENANT,
        tenant_id="tenant-1",
        project_ids=("project-1",),
        capability="tenant.operate.read",
        data_classification="metadata_only",
    )


def _stamp(state: DataState = DataState.PARTIAL) -> SourceStamp:
    return SourceStamp("1h", "2026-07-12T08:00:00Z", 0.5, "2026-07-12T07:59:00Z", "fixture", state)


def _overview() -> OperateOverview:
    return OperateOverview(
        scope=_scope(),
        metrics=(OperateMetric("health", None, "state", _stamp(DataState.NO_TELEMETRY)),),
        release_summary_state="available_additive",
    )


def _asset() -> FleetAsset:
    return FleetAsset(
        asset_id="asset-1",
        kind=AssetKind.AGENT,
        owner="owner-1",
        scope=_scope(),
        environment_mode="binding_required",
        binding="binding-v1",
        version="v1",
        status="active",
        risk="R1",
        classification="metadata_only",
        dependency="dep-v1",
        last_used="2026-07-12T08:00:00Z",
        allowed_actions=("operate.asset.read",),
        private_provider_id="provider-private",
        secret_ref="secretref://provider",
        internal_endpoint="http://internal.invalid",
        private_dataset_document_index_id="dataset-private",
    )


def _fleet() -> FleetInventory:
    return FleetInventory(scope=_scope(), stamp=_stamp(), assets=(_asset(),), limit=50, has_more=False)


def _showback() -> ShowbackRecord:
    return ShowbackRecord(
        scope=_scope(),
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
        stamp=_stamp(),
    )


def test_operate_scope_blocks_wrong_platform_and_tenant_capabilities() -> None:
    with pytest.raises(ValueError, match="platform_operate_requires_platform_capability"):
        OperateScope(OperateScopeLevel.PLATFORM, None, (), "tenant.operate.read", "metadata_only")
    with pytest.raises(ValueError, match="tenant_operate_must_not_use_platform_capability"):
        OperateScope(OperateScopeLevel.TENANT, "tenant-1", ("project-1",), "platform.operate.read", "metadata_only")

    assert PLATFORM_ROUTE_ALLOWED is False
    assert CROSS_TENANT_OPERATE_ALLOWED is False
    assert COST_QUOTA_AUTHORITATIVE is False
    assert R3_R4_PLATFORM_ACTIONS_ALLOWED is False


def test_overview_keeps_missing_no_telemetry_partial_explicit_not_zero_green() -> None:
    overview = _overview().public()

    metric = overview["metrics"][0]
    assert metric["value"] is None
    assert metric["state"] == "no_telemetry"
    assert metric["missing_not_zero"] is True
    assert metric["source"]["treated_as_zero_or_green"] is False
    assert overview["project page platform totals=0"] is True
    assert overview["platform_totals_flow_to_project_pages"] is False


def test_fleet_redacts_private_ids_secretref_and_internal_endpoint() -> None:
    public = _asset().public()

    assert public["private asset ID redaction"] is True
    assert public["private_provider_id"] is None
    assert public["SecretRef"] is None
    assert public["internal_endpoint"] is None
    assert public["private_dataset_document_index_id"] is None


def test_showback_is_non_authoritative_and_missing_attribution_is_partial() -> None:
    public = _showback().public()

    assert public["non-authoritative"] is True
    assert public["cost_quota_authoritative"] is False
    assert public["forecast"] is None
    assert public["missing_attribution_is_partial"] is True
    assert public["price version"] == "price-v1"
    assert public["currency"] == "USD"
    assert public["exchange date"] == "2026-07-12"


def test_drilldown_allows_only_fleet_project_agent_trace_path_with_second_auth() -> None:
    assert DrilldownLink("fleet", "project", "project://project-1").public()["second membership authorization"] is True
    assert DrilldownLink("project", "agent", "agent://agent-1").public()["fleet -> project -> agent -> trace"] is True
    assert DrilldownLink("agent", "trace", "trace://trace-1").public()["path"] == "agent -> trace"
    with pytest.raises(ValueError, match="unsupported_drilldown_path"):
        DrilldownLink("fleet", "trace", "trace://trace-1")


def test_operate_service_keeps_platform_route_cost_authority_and_r3_r4_closed() -> None:
    service = OperateProofService(overview=_overview(), fleet=_fleet(), showback=(_showback(),))

    overview = service.overview_public()
    showback = service.showback_public()
    drilldown = service.drilldown_public()
    assert overview["platform_route_allowed"] is False
    assert overview["cross_tenant_operate_allowed"] is False
    assert overview["r3_r4_platform_actions_allowed"] is False
    assert showback["cost_quota_authoritative"] is False
    assert showback["non-authoritative"] is True
    assert len(drilldown["links"]) == 3


def test_in_memory_repositories_hold_only_local_proof_models() -> None:
    overview_repo = InMemoryOperateReadModelRepository()
    fleet_repo = InMemoryFleetInventoryRepository()
    showback_repo = InMemoryShowbackRepository()

    overview_repo.put("tenant-1", _overview())
    fleet_repo.put("tenant-1", _fleet())
    showback_repo.put("record-1", _showback())

    assert overview_repo.get("tenant-1").release_summary_state == "available_additive"
    assert fleet_repo.get("tenant-1").assets[0].kind == AssetKind.AGENT
    assert showback_repo.list_all()[0].price_version == "price-v1"


def test_fixture_operate_aggregate_has_required_safety_flags() -> None:
    proof = build_operate_proof()

    assert proof["project page platform totals=0"] is True
    assert proof["platform_route_allowed"] is False
    assert proof["cross_tenant_operate_allowed"] is False
    assert proof["cost_quota_authoritative"] is False
    assert proof["r3_r4_platform_actions_allowed"] is False
    assert proof["fleet"]["items"][0]["private_provider_id"] is None
