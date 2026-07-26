"""Control Plane v2 canonical-scope echo contract.

The v1 console's refreshOverview pipeline rejects every response that does not
carry a server-validated ``scope`` (requireCanonicalScope).  These tests pin:

- the five overview data sources echo ``scope.project``/``scope.tenant_id``;
- explicit unknown project/profile selectors fail closed with 400 instead of
  silently returning an empty or zero-valued body.

They use temp repositories only and never touch real data/*.db.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

import app.gateway.main as main
from app.observability.usage_ledger import UsageLedger
from app.persistence.run_event_repo import RunEventRepository
from vango_harness.context import Identity

OVERVIEW_SCOPED_ENDPOINTS = (
    "/v1/agent/tool-catalog",
    "/v1/extensions/packages",
    "/v1/extensions/skills",
    "/v1/admin/runs",
    "/v1/admin/usage",
)


def _admin_ident() -> Identity:
    return Identity(
        user_id="admin-a",
        channel_user_id="admin-a",
        roles=["admin"],
        permissions=["*"],
        attrs={"tenant_id": "tenant-a", "tenant_source": "test"},
    )


def _patch_identity(monkeypatch, ident: Identity) -> None:
    async def _fake(request, fallback_user="demo-user"):
        return ident

    monkeypatch.setattr(main, "_identity", _fake)


def _patch_temp_stores(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(main, "_RUN_EVENTS", RunEventRepository(str(tmp_path / "events.db")))
    monkeypatch.setattr(main, "_USAGE_LEDGER", UsageLedger(str(tmp_path / "usage.db")))


def _canonical_scope(body: dict) -> dict | None:
    scope = body.get("scope")
    if isinstance(scope, dict):
        return scope
    data = body.get("data")
    if isinstance(data, dict) and isinstance(data.get("scope"), dict):
        return data["scope"]
    return None


def test_refresh_overview_scoped_endpoints_echo_canonical_scope(monkeypatch, tmp_path):
    _patch_identity(monkeypatch, _admin_ident())
    _patch_temp_stores(monkeypatch, tmp_path)
    client = TestClient(main.app)

    for path in OVERVIEW_SCOPED_ENDPOINTS:
        resp = client.get(path, params={"project": "biao"})

        assert resp.status_code == 200, path
        scope = _canonical_scope(resp.json())
        assert scope is not None, f"{path} must echo a canonical scope"
        assert scope["project"] == "biao", path
        assert scope["tenant_id"] == "tenant-a", path
        assert scope["profile_scope"] in {"exact", "not_applicable"}, path


def test_refresh_overview_scoped_endpoints_echo_profile_when_selected(monkeypatch, tmp_path):
    _patch_identity(monkeypatch, _admin_ident())
    _patch_temp_stores(monkeypatch, tmp_path)
    client = TestClient(main.app)

    for path in ("/v1/agent/tool-catalog", "/v1/extensions/packages", "/v1/extensions/skills", "/v1/admin/usage"):
        resp = client.get(path, params={"project": "biao", "profile_key": "biao"})

        assert resp.status_code == 200, path
        scope = _canonical_scope(resp.json())
        assert scope is not None, path
        assert scope["project"] == "biao", path
        assert scope["profile_key"] == "biao", path
        assert scope["profile_scope"] == "exact", path


def test_admin_selector_endpoints_fail_closed_on_unknown_scope(monkeypatch, tmp_path):
    _patch_identity(monkeypatch, _admin_ident())
    _patch_temp_stores(monkeypatch, tmp_path)
    client = TestClient(main.app)

    cases = (
        ("/v1/admin/runs", {"project": "no-such-project"}, "unknown_project"),
        ("/v1/admin/usage", {"project": "no-such-project"}, "unknown_project"),
        ("/v1/admin/usage", {"project": "biao", "profile_key": "no-such-profile"}, "unknown_profile"),
        ("/v1/admin/doctor/status", {"project": "no-such-project"}, "unknown_project"),
        ("/v1/admin/doctor/status", {"project": "biao", "profile_key": "no-such-profile"}, "unknown_profile"),
        ("/v1/admin/observability/summary", {"project": "no-such-project"}, "unknown_project"),
    )
    for path, params, detail in cases:
        resp = client.get(path, params=params)

        assert resp.status_code == 400, (path, params)
        body = resp.json()
        assert body["detail"] == detail, (path, params)
        assert body["scope"] == "unsupported", (path, params)


def test_observability_summary_echoes_validated_scope(monkeypatch, tmp_path):
    _patch_identity(monkeypatch, _admin_ident())
    _patch_temp_stores(monkeypatch, tmp_path)

    resp = TestClient(main.app).get("/v1/admin/observability/summary", params={"project": "biao"})

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["project"] == "biao"
    assert data["tenant_id"] == "tenant-a"
    assert data["scope"]["project"] == "biao"
    assert data["scope"]["profile_scope"] == "not_applicable"
