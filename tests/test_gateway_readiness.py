from fastapi.testclient import TestClient

import app.gateway.main as main
from vango_harness.context import Identity


def test_ready_reports_default_sqlite_persistence():
    resp = TestClient(main.app).get("/ready")

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    persistence = data["dependencies"]["persistence"]
    assert persistence["backend"] in {"sqlite", "pg"}
    assert "pg" in persistence


def _ident(roles=("admin",), tenant_id="tenant-a"):
    return Identity(
        user_id="admin-a",
        channel_user_id="admin-a",
        roles=list(roles),
        permissions=["*"] if "admin" in roles or "super_admin" in roles else [],
        attrs={"tenant_id": tenant_id, "tenant_source": "test"},
    )


def test_admin_readiness_summary_requires_identity_before_readiness_query(monkeypatch):
    async def no_identity(request, fallback_user="demo-user"):
        return None

    async def fail_if_called():
        raise AssertionError("unauthenticated readiness summary must not query readiness")

    monkeypatch.setattr(main, "_identity", no_identity)
    monkeypatch.setattr(main, "_gateway_readiness_status", fail_if_called)

    resp = TestClient(main.app).get("/v1/admin/readiness-summary")

    assert resp.status_code == 401


def test_admin_readiness_summary_requires_admin_before_readiness_query(monkeypatch):
    async def viewer_identity(request, fallback_user="demo-user"):
        return _ident(roles=("viewer",))

    async def fail_if_called():
        raise AssertionError("non-admin readiness summary must not query readiness")

    monkeypatch.setattr(main, "_identity", viewer_identity)
    monkeypatch.setattr(main, "_gateway_readiness_status", fail_if_called)

    resp = TestClient(main.app).get("/v1/admin/readiness-summary")

    assert resp.status_code == 403


def test_admin_readiness_summary_returns_authorized_redacted_summary(monkeypatch):
    async def admin_identity(request, fallback_user="demo-user"):
        return _ident()

    async def fake_readiness():
        return {
            "ok": False,
            "dependencies": {
                "persistence": {
                    "ok": False,
                    "backend": "sqlite",
                    "detail": "D:/secret/local.db",
                    "failed_gates": ["db_down", "migration_pending"],
                },
                "audit_signing": {
                    "ok": True,
                    "configured": False,
                    "required": False,
                    "verification_status": "unverifiable",
                },
            },
        }

    monkeypatch.setattr(main, "_identity", admin_identity)
    monkeypatch.setattr(main, "_gateway_readiness_status", fake_readiness)

    resp = TestClient(main.app).get("/v1/admin/readiness-summary")

    assert resp.status_code == 503
    data = resp.json()
    assert data["summary"]["source"] == "authorized_admin_summary"
    assert data["summary"]["public_ready_dependency"] is False
    assert data["dependencies"]["persistence"]["failed_gate_count"] == 2
    assert "failed_gates" not in data["dependencies"]["persistence"]
    assert "detail" not in data["dependencies"]["persistence"]
    assert "D:/secret/local.db" not in str(data)


def test_admin_readiness_summary_includes_workspace_binding_metrics(monkeypatch):
    async def admin_identity(request, fallback_user="demo-user"):
        return _ident()

    async def fake_readiness():
        return {
            "ok": True,
            "dependencies": {
                "workspace_binding_metrics": {
                    "ok": True,
                    "rejection_total": 2,
                    "state_shadow_total": 1,
                    "content_included": False,
                    "detail": "D:/secret/local.db",
                },
            },
        }

    monkeypatch.setattr(main, "_identity", admin_identity)
    monkeypatch.setattr(main, "_gateway_readiness_status", fake_readiness)

    resp = TestClient(main.app).get("/v1/admin/readiness-summary")

    assert resp.status_code == 200
    data = resp.json()
    metrics = data["dependencies"]["workspace_binding_metrics"]
    assert metrics["ok"] is True
    assert metrics["rejection_total"] == 2
    assert metrics["state_shadow_total"] == 1
    assert "detail" not in metrics
    assert "secret" not in str(data)


def test_p02_cors_policy_allows_local_non_public_wildcard_config():
    origins = main.validate_cors_startup_policy(
        {
            "yudao": {"auth_mode": "real"},
            "cors": {"origins": ["*"]},
        }
    )

    assert origins == ["*"]


def test_p02_cors_policy_rejects_production_wildcard_origin():
    try:
        main.validate_cors_startup_policy(
            {
                "environment": "production",
                "cors": {"origins": ["*"]},
            }
        )
    except main.TenantPolicyError as exc:
        assert "wildcard_origin" in str(exc)
    else:
        raise AssertionError("production wildcard CORS must fail")


def test_p02_cors_policy_rejects_public_exposure_non_https_origin():
    try:
        main.validate_cors_startup_policy(
            {
                "p02": {"public_exposure_approved": True},
                "cors": {"origins": ["http://control.example.com"]},
            }
        )
    except main.TenantPolicyError as exc:
        assert "non_https_origin" in str(exc)
    else:
        raise AssertionError("public exposure non-https CORS must fail")


def test_p02_cors_policy_rejects_origin_with_path():
    try:
        main.validate_cors_startup_policy(
            {
                "deployment": {"production_exposure_approved": True},
                "cors": {"origins": ["https://control.example.com/app"]},
            }
        )
    except main.TenantPolicyError as exc:
        assert "origin_must_not_include_path" in str(exc)
    else:
        raise AssertionError("CORS origin with path must fail")


def test_p02_cors_policy_rejects_origin_with_query_or_missing_host():
    for origin, reason in (
        ("https://control.example.com?debug=true", "origin_must_not_include_path"),
        ("https://", "missing_origin_host"),
    ):
        try:
            main.validate_cors_startup_policy(
                {
                    "deployment": {"production_exposure_approved": True},
                    "cors": {"origins": [origin]},
                }
            )
        except main.TenantPolicyError as exc:
            assert reason in str(exc)
        else:
            raise AssertionError(f"CORS origin must fail: {origin}")


def test_p02_cors_policy_accepts_exact_https_origin_for_public_exposure():
    origins = main.validate_cors_startup_policy(
        {
            "ingress": {"public_exposure_approved": True},
            "cors": {"origins": ["https://control.example.com"]},
        }
    )

    assert origins == ["https://control.example.com"]
