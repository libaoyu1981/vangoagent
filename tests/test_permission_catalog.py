from pathlib import Path

from app.gateway.agent_profiles import _truthy, build_agent_profiles
from app.gateway.permission_catalog import AGENT_PERMISSION_CATALOG, build_default_tool_permissions, permission_codes
from app.gateway.tool_catalog import list_tool_catalog, permission_codes_for_project, tool_names_for_permissions
from app.gateway.tool_permissions import DEFAULT_TOOL_PERMISSIONS
from scripts.render_yudao_agent_permissions_sql import render_sql


class _Project:
    intent_keywords = {}
    intent_default = "default"
    sub_prompt = ""
    mcp_rls_attrs = ()

    def __init__(self, key: str, default_skill: str):
        self.key = key
        self.default_skill = default_skill

    def build_tools(self):
        return []


def test_permission_catalog_codes_are_unique():
    codes = permission_codes()
    assert len(codes) == len(set(codes))
    assert all(code.startswith("agent:") for code in codes)
    assert all(item.description for item in AGENT_PERMISSION_CATALOG)
    assert {item.risk_level for item in AGENT_PERMISSION_CATALOG} <= {"low", "medium", "high"}


def test_permission_catalog_drives_default_tool_mapping():
    generated = build_default_tool_permissions()
    assert DEFAULT_TOOL_PERMISSIONS == generated
    assert generated["yc_record_plan"] == ["agent:yanchang:plan:write"]
    assert generated["yc_weighbill_write"] == ["agent:yanchang:weighbill:write"]


def test_tool_catalog_exposes_business_metadata():
    catalog = list_tool_catalog("yanchang", include_system=True)
    plan = next(item for item in catalog if item["tool_name"] == "yc_record_plan")

    assert plan["display_name"] != plan["tool_name"]
    assert plan["required_permission"] == "agent:yanchang:plan:write"
    assert plan["risk_level"] == "high"
    assert plan["data_domains"] == ["yanchang.transport_plan"]
    assert any(item["project_code"] == "system" for item in catalog)


def test_agent_profiles_declare_capabilities_without_granting_permissions():
    profiles = build_agent_profiles(
        [_Project("biao", "biao-assistant"), _Project("yanchang", "yanchang-assistant")],
        {"default_model": "m", "default_embedding": "e"},
    )
    profile = profiles["yanchang"]
    data = profile.to_dict()

    assert profile.default_model == "m"
    assert profile.default_skill == "yanchang-assistant"
    assert "agent:yanchang:plan:write" in profile.permission_codes
    assert "agent:system:skill:activate" in profile.permission_codes
    assert "yc_record_plan" in profile.tool_names
    assert data["permissions_are_grants"] is False


def test_http_capability_excluded_from_profile_tool_names_but_kept_for_gating():
    # M2: yc_weighbill_write is an HTTP capability (surface=http), not an agent tool.
    yc_codes = permission_codes_for_project("yanchang")
    tool_names = tool_names_for_permissions(yc_codes)

    assert "yc_weighbill_write" not in tool_names  # model can never call it
    assert "yc_record_plan" in tool_names          # real agent tool still listed
    # but the permission->capability map MUST keep it so the HTTP upload path stays gated
    assert build_default_tool_permissions()["yc_weighbill_write"] == ["agent:yanchang:weighbill:write"]


def test_tool_catalog_marks_capability_surface():
    # M2: the catalog still shows the capability but labels its surface for the UI.
    catalog = {item["tool_name"]: item for item in list_tool_catalog("yanchang")}
    assert catalog["yc_weighbill_write"]["surface"] == "http"
    assert catalog["yc_record_plan"]["surface"] == "tool"


def test_profile_permission_codes_override_filters_unknown_codes():
    # M3: an override referencing a code not in the catalog is dropped (not silently kept).
    profiles = build_agent_profiles(
        [_Project("yanchang", "yc")],
        {"agent_profiles": {"yanchang": {"permission_codes": ["agent:yanchang:plan:read", "agent:bogus:nope"]}}},
    )
    assert profiles["yanchang"].permission_codes == ("agent:yanchang:plan:read",)


def test_profile_permission_codes_all_invalid_falls_back_to_project_defaults():
    # M3: an all-invalid override must not produce a silently empty (toolless) profile.
    profiles = build_agent_profiles(
        [_Project("yanchang", "yc")],
        {"agent_profiles": {"yanchang": {"permission_codes": ["agent:bogus:nope"]}}},
    )
    assert "agent:yanchang:plan:write" in profiles["yanchang"].permission_codes


def test_truthy_treats_empty_as_enabled():
    # L3: empty/whitespace/None default to True; only explicit falsy strings disable.
    assert _truthy("") is True
    assert _truthy(None) is True
    assert _truthy("  ") is True
    assert _truthy("false") is False
    assert _truthy("0") is False
    assert _truthy(False) is False


def test_blank_enabled_override_keeps_profile_enabled():
    # L3: a config override with enabled left blank must not accidentally disable the profile.
    profiles = build_agent_profiles(
        [_Project("biao", "b")],
        {"agent_profiles": {"biao": {"enabled": ""}}},
    )
    assert profiles["biao"].enabled is True


def test_generated_yudao_sql_is_in_sync_with_catalog():
    sql_path = Path("deploy/yudao/sql/mysql/vangoagent-agent-permissions.sql")
    generated_sql = render_sql().strip()
    persisted_sql = sql_path.read_text(encoding="utf-8").strip()

    assert persisted_sql == generated_sql
    for item in AGENT_PERMISSION_CATALOG:
        assert item.code in persisted_sql
        assert item.name in persisted_sql
