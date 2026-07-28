from __future__ import annotations

import pytest

from app.community_edition.runtime import (
    EDITION_REPAIR_PATHS,
    CommunityDeniedError,
    CommunityService,
    feature_for_http_request,
)


def _config(**community):
    return {
        "deployment": {"purpose": "development", "role": "development-test"},
        "tools_mode": "inproc",
        "community": {
            "enabled_profile_keys": ["crm", "erp", "mall"],
            "max_enabled_agent_profiles": 3,
            **community,
        },
    }


def test_community_http_policy_is_method_aware_and_default_deny() -> None:
    assert feature_for_http_request("/v1/chat", "POST") == "agent.run.interactive"
    assert feature_for_http_request("/v1/workspaces", "GET") == "workspace.read"
    assert feature_for_http_request("/v1/workspaces", "POST") == "workspace.create"
    assert (
        feature_for_http_request("/v1/workspaces/wsp_1", "PATCH")
        == "workspace.update_current"
    )
    assert (
        feature_for_http_request(
            "/v1/workspaces/wsp_1/agents/crm:enable",
            "POST",
        )
        == "agent.profile.toggle_official"
    )
    assert (
        feature_for_http_request("/v1/workspaces/wsp_1/agents", "GET")
        == "workspace.read"
    )
    for path, method in (
        ("/v1/workspaces/wsp_1/unknown", "GET"),
        ("/v1/workspaces/wsp_1/agents/evil:disable", "POST"),
        ("/v1/workspaces/wsp_1/agents/crm:enable", "PATCH"),
        ("/v1/workspaces/wsp_1/agents", "PATCH"),
    ):
        assert feature_for_http_request(path, method) == "community.http.unclassified"
    assert feature_for_http_request("/v1/conversations", "GET") == "local.state.read"
    assert (
        feature_for_http_request("/v1/conversations/example", "PATCH")
        == "local.state.write"
    )
    assert (
        feature_for_http_request("/v1/admin/automation/status", "GET") == "status.read"
    )
    assert (
        feature_for_http_request("/v1/admin/automation/fire-due", "POST")
        == "automation.run"
    )
    assert feature_for_http_request("/v1/hooks/example", "POST") == "webhook.public"
    assert (
        feature_for_http_request("/v1/new-unknown-route", "GET")
        == "community.http.unclassified"
    )
    assert (
        feature_for_http_request("/v1/new-unknown-route", "POST")
        == "community.http.unclassified"
    )
    assert feature_for_http_request("/health", "GET") is None


def test_unclassified_and_enterprise_capabilities_are_denied() -> None:
    service = CommunityService.from_config(_config())

    for feature in (
        "community.http.unclassified",
        "governance.enterprise",
        "runtime.production",
        "automation.run",
        "im.integration",
        "mcp.manage",
    ):
        with pytest.raises(CommunityDeniedError) as denied:
            service.require(feature, operation=f"test:{feature}")
        assert denied.value.feature == feature


def test_backup_run_is_not_an_edition_repair_bypass() -> None:
    assert "/v1/admin/backup/status" in EDITION_REPAIR_PATHS
    assert "/v1/admin/backup/run" not in EDITION_REPAIR_PATHS


def test_community_rejects_mcp_mode_at_startup() -> None:
    config = _config()
    config["tools_mode"] = "mcp"

    with pytest.raises(ValueError, match="disables MCP"):
        CommunityService.from_config(config)


def test_community_cors_accepts_exact_loopback_and_rejects_broad_origins() -> None:
    service = CommunityService.from_config(_config())

    assert service.validate_cors_origins(
        ["http://127.0.0.1:5999", "http://localhost:5999"]
    ) == ["http://127.0.0.1:5999", "http://localhost:5999"]
    assert service.validate_cors_origins([]) == []

    for origin in (
        "*",
        "null",
        "file://",
        "https://example.com",
        "http://localhost:5999/",
        "http://localhost:5999/path",
    ):
        with pytest.raises(ValueError):
            service.validate_cors_origins([origin])


def test_private_lab_requires_demo_ack_and_private_https_origin() -> None:
    with pytest.raises(ValueError, match="requires purpose=demo"):
        CommunityService.from_config(_config(exposure_mode="private-lab"))

    config = _config(exposure_mode="private-lab", demo_exposure_ack=True)
    config["deployment"] = {"purpose": "demo", "role": "demo"}
    service = CommunityService.from_config(config)

    assert service.validate_cors_origins(["https://192.168.1.20:5999"]) == [
        "https://192.168.1.20:5999"
    ]
    with pytest.raises(ValueError, match="private-address"):
        service.validate_cors_origins(["https://example.com"])
