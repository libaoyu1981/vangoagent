from __future__ import annotations

from dataclasses import dataclass

import pytest

from app.community_edition import CommunityDeniedError, CommunityService


def _config(**community):
    return {
        "deployment": {"purpose": "development", "role": "development-test"},
        "community": {
            "enabled_profile_keys": ["crm", "erp", "mall"],
            "max_enabled_agent_profiles": 3,
            **community,
        },
    }


@dataclass
class _Profile:
    key: str
    project_code: str
    enabled: bool = True


def test_community_service_is_fixed_to_non_production() -> None:
    with pytest.raises(ValueError, match="refuses production deployment"):
        CommunityService.from_config(
            {"deployment": {"purpose": "production", "role": "production-primary"}}
        )


def test_community_service_enforces_exact_official_profile_set() -> None:
    with pytest.raises(ValueError, match="fixed at 3"):
        CommunityService.from_config(_config(max_enabled_agent_profiles=4))

    with pytest.raises(ValueError, match="exactly crm, erp, and mall"):
        CommunityService.from_config(
            _config(
                enabled_profile_keys=["biao", "crm", "erp"],
                max_enabled_agent_profiles=3,
            )
        )


def test_community_service_exposes_only_three_official_profiles() -> None:
    service = CommunityService.from_config(_config())
    profiles = {
        "biao": _Profile("biao", "biao"),
        "crm": _Profile("crm", "crm"),
        "erp": _Profile("erp", "erp"),
        "mall": _Profile("mall", "mall"),
    }
    service.validate_profile_catalog(profiles)

    assert not service.is_profile_allowed("biao")
    assert service.is_profile_allowed("mall")
    assert service.is_profile_available("mall")
    assert not service.is_profile_available("biao")
    assert not service.allows("runtime.production")
    assert service.status_public()["commercial_production"] == "not_permitted"
    assert service.status_public()["limits"]["max_enabled_agent_instances"] == 3

    with pytest.raises(CommunityDeniedError) as profile_error:
        service.require_profile("biao", operation="test.removed_profile")
    assert profile_error.value.feature == "profile.enabled"

    with pytest.raises(CommunityDeniedError) as production_error:
        service.require("runtime.production", operation="test.production")
    assert production_error.value.feature == "runtime.production"

    with pytest.raises(CommunityDeniedError) as workspace_error:
        service.require_workspace_count(2, operation="test.second_workspace")
    assert workspace_error.value.feature == "workspace.count"


def test_community_service_never_exposes_enterprise_identity_or_key_material() -> None:
    status = CommunityService.from_config(_config()).status_public()

    assert status["edition"] == "community"
    assert status["production_capable"] is False
    assert "license_id" not in status
    assert "license_sha256" not in status
    assert "customer_id" not in status
