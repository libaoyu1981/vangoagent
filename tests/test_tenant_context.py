import pytest

from app.gateway.auth.yudao import YudaoAuth
from app.gateway.tenant import TenantPolicyError, tenant_context_from_identity, validate_rls_startup_policy
from vango_harness.context import Identity, RunContext, TenantContext


def test_yudao_snapshot_maps_tenant_attrs():
    ident = YudaoAuth._to_identity(
        {
            "userId": "u",
            "roles": ["viewer"],
            "permissions": [],
            "tenantId": "tenant-a",
            "orgId": "org-1",
            "dataScopeVersion": "v7",
            "dataScope": "ALL",
        }
    )

    assert ident.attrs["tenant_id"] == "tenant-a"
    assert ident.attrs["tenant_source"] == "yudao"
    assert ident.attrs["org_id"] == "org-1"
    assert ident.attrs["data_scope_version"] == "v7"


def test_tenant_context_prefers_identity_attrs():
    ident = Identity(user_id="u", attrs={"tenant_id": "tenant-a", "org_id": "org-1"})

    tenant = tenant_context_from_identity(ident, {"yudao": {"auth_mode": "real"}}, auth_mode="real")

    assert tenant.tenant_id == "tenant-a"
    assert tenant.org_id == "org-1"
    assert tenant.source == "yudao"


def test_mock_mode_can_use_header_or_default():
    ident = Identity(user_id="u")
    cfg = {"yudao": {"auth_mode": "mock"}}

    assert tenant_context_from_identity(ident, cfg, headers={"x-vango-tenant": "tenant-h"}).tenant_id == "tenant-h"
    assert tenant_context_from_identity(ident, cfg).tenant_id == "default"


def test_real_mode_without_tenant_fails_closed():
    ident = Identity(user_id="u")

    with pytest.raises(TenantPolicyError):
        tenant_context_from_identity(ident, {"yudao": {"auth_mode": "real"}}, auth_mode="real")


def test_config_tenant_can_back_single_tenant_real_deployment():
    ident = Identity(user_id="u")

    tenant = tenant_context_from_identity(
        ident,
        {"yudao": {"auth_mode": "real", "tenant_id": 1}},
        auth_mode="real",
    )

    assert tenant.tenant_id == "1"
    assert tenant.source == "config"


def test_rls_startup_guard_real_fails_without_explicit_override():
    cfg = {"yudao": {"auth_mode": "real"}, "security": {"rls_allow_unscoped": True}}

    with pytest.raises(TenantPolicyError):
        validate_rls_startup_policy(cfg)


def test_rls_startup_guard_allows_explicit_dangerous_override_and_mock():
    assert validate_rls_startup_policy(
        {
            "yudao": {"auth_mode": "real"},
            "security": {
                "rls_allow_unscoped": True,
                "allow_dangerous_rls_unscoped_in_real": True,
            },
        }
    ) is True
    assert validate_rls_startup_policy({"yudao": {"auth_mode": "mock"}, "security": {"rls_allow_unscoped": True}}) is True


def test_run_context_syncs_tenant_context_and_legacy_tenant_id():
    ctx = RunContext(
        run_id="r",
        thread_id="t",
        identity=Identity(user_id="u"),
        tenant=TenantContext(tenant_id="tenant-a", source="test"),
    )
    assert ctx.tenant_id == "tenant-a"

    legacy = RunContext(run_id="r", thread_id="t", identity=Identity(user_id="u"), tenant_id="tenant-b")
    assert legacy.tenant.tenant_id == "tenant-b"
    assert legacy.tenant.source == "legacy"
