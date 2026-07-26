from __future__ import annotations

import pytest

from app.gateway.biao_pilot import (
    ALLOWED_RUM_METRICS,
    AutoStopRollbackProof,
    ExposureRecordProof,
    FeatureFlagPlan,
    PilotProofError,
    RUMMetadataProof,
    ShadowSnapshot,
    StopTrigger,
    build_biao_readonly_pilot_proof,
    compare_shadow_snapshots,
)


def test_p17_flag_plan_is_scoped_default_off_and_readonly() -> None:
    plan = FeatureFlagPlan(tenant_id="tenant-biao", project_id="biao", user_scope=("internal-operator",))
    public = plan.public()

    assert public["flag plan proof"] is True
    assert public["tenant_id"] == "tenant-biao"
    assert public["project_id"] == "biao"
    assert public["default_off"] is True
    assert public["production_enabled"] is False
    assert public["write_actions_opened"] is False
    assert public["cohort_layers"] == ["internal_operator", "limited_biao_users", "broader_biao_readonly"]
    with pytest.raises(PilotProofError, match="default off"):
        FeatureFlagPlan(
            tenant_id="tenant-biao",
            project_id="biao",
            user_scope=("internal-operator",),
            production_enabled=True,
        )
    with pytest.raises(PilotProofError, match="biao"):
        FeatureFlagPlan(tenant_id="tenant-a", project_id="other", user_scope=("internal-operator",))


def test_p17_exposure_record_has_versions_ids_and_rejects_sensitive_capture() -> None:
    exposure = ExposureRecordProof(
        tenant_id="tenant-biao",
        project_id="biao",
        user_id="internal-operator",
        frontend_version="front-v",
        backend_version="back-v",
        feature_flag_version="flag-v",
        route_id="workspace-portfolio-v2",
        session_id="session-a",
        request_id="request-a",
        trace_id="trace-a",
        metadata={"capture": "metadata-only"},
    )

    public = exposure.public()
    assert public["exposure record proof"] is True
    assert public["frontend version"] == "front-v"
    assert public["backend version"] == "back-v"
    assert public["feature flag version"] == "flag-v"
    assert public["route ID"] == "workspace-portfolio-v2"
    assert public["session ID"] == "session-a"
    assert public["request ID"] == "request-a"
    assert public["trace ID"] == "trace-a"
    assert public["no content/body capture"] is True
    with pytest.raises(PilotProofError, match="sensitive capture"):
        ExposureRecordProof(
            tenant_id="tenant-biao",
            project_id="biao",
            user_id="internal-operator",
            frontend_version="front-v",
            backend_version="back-v",
            feature_flag_version="flag-v",
            route_id="workspace",
            session_id="session",
            request_id="request",
            trace_id="trace",
            metadata={"prompt": "should-not-capture"},
        )


def _snapshot(**overrides: object) -> ShadowSnapshot:
    data = {
        "scope": {"tenant_id": "tenant-biao", "project_id": "biao"},
        "state": "ok",
        "as_of": "2026-07-12T00:00:00Z",
        "order": ("project-a", "project-b"),
        "allowed_actions": ("project.read",),
        "values": {"health": "ok"},
    }
    data.update(overrides)
    return ShadowSnapshot(**data)  # type: ignore[arg-type]


def test_p17_shadow_diff_is_side_effect_free_and_stops_on_scope_or_missing_diff() -> None:
    same = compare_shadow_snapshots(_snapshot(), _snapshot())
    assert same.auto_stop_required is False
    assert same.side_effect_free is True
    assert same.write_amplification == 0

    changed = compare_shadow_snapshots(
        _snapshot(),
        _snapshot(scope={"tenant_id": "tenant-biao", "project_id": "biao"}, values={}),
    )
    assert changed.auto_stop_required is True
    assert "missing is not zero" in changed.differences

    cross_scope = compare_shadow_snapshots(
        _snapshot(),
        _snapshot(scope={"tenant_id": "tenant-biao", "project_id": "other"}),
    )
    assert cross_scope.auto_stop_required is True
    assert "cross-scope diff" in cross_scope.differences


def test_p17_rum_metadata_is_allowlisted_and_rejects_content_or_pii_labels() -> None:
    rum = RUMMetadataProof(metrics=tuple(sorted(ALLOWED_RUM_METRICS)), labels={"surface": "control-v2", "cohort": "p17-r0"})

    assert rum.public()["RUM metadata proof"] is True
    assert rum.public()["no content/body capture"] is True
    with pytest.raises(PilotProofError, match="unsupported RUM metrics"):
        RUMMetadataProof(metrics=("custom-metric",), labels={"surface": "control-v2"})
    with pytest.raises(PilotProofError, match="sensitive capture"):
        RUMMetadataProof(metrics=("LCP",), labels={"tenant_id": "tenant-biao"})


def test_p17_auto_stop_rollback_has_required_triggers_and_no_external_effects() -> None:
    rollback = AutoStopRollbackProof()
    result = rollback.evaluate((StopTrigger.RAW_EXPOSURE,))
    public = rollback.public()

    assert result["auto_stop_required"] is True
    assert "disable cohort flag" in result["actions"]
    assert "clear incompatible cache" in result["actions"]
    assert "legacy hardened read-only path" in result["actions"]
    assert "RUM evidence retention" in result["actions"]
    assert public["external_side_effects"] is False
    with pytest.raises(PilotProofError, match="side effect"):
        AutoStopRollbackProof(external_side_effects=True)


def test_p17_bundle_does_not_enable_enterprise_or_production_cohort() -> None:
    bundle = build_biao_readonly_pilot_proof()
    public = bundle.public()

    assert public["P17-R0 proof"] is True
    assert public["enterprise_ready"] is False
    assert public["production_cohort_enabled"] is False
    assert public["flag"]["default_off"] is True
    assert public["exposure"]["no content/body capture"] is True
    assert public["RUM"]["no content/body capture"] is True
