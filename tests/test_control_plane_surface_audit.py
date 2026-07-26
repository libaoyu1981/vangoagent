from __future__ import annotations

import pytest

from scripts.audit_control_plane_surface import (
    DYNAMIC_ACTION_FAMILIES,
    SurfaceAuditError,
    actions_for_routes,
    build_document,
    check_baseline,
    extract_routes_from_source,
)


def test_gateway_surface_baseline_is_current() -> None:
    document = build_document()
    assert not check_baseline(document)


def test_dynamic_routes_expand_to_distinct_machine_codes() -> None:
    document = build_document()
    dynamic = [item for item in document["actions"] if item["handler"] in DYNAMIC_ACTION_FAMILIES]
    codes = {item["code"] for item in dynamic}
    assert "automation.job.approve" in codes
    assert "automation.job.run" in codes
    assert "automation.webhook.enable" in codes
    assert "im.channel.rollback" in codes
    assert "im.binding.disable" in codes
    assert len(codes) == len(dynamic)


def test_unmapped_dynamic_route_fails_static_inventory() -> None:
    source = """
from fastapi import FastAPI
app = FastAPI()

@app.post("/v1/example/{action}")
async def unknown_dynamic(action: str):
    if action not in {"approve"}:
        raise ValueError("unsupported")
"""
    with pytest.raises(SurfaceAuditError, match="lacks a P00 action family mapping"):
        extract_routes_from_source(source)


def test_non_unique_action_codes_are_rejected() -> None:
    source = """
from fastapi import FastAPI
app = FastAPI()

@app.get("/v1/a-b")
async def first():
    return {}

@app.get("/v1/a_b")
async def second():
    return {}
"""
    with pytest.raises(SurfaceAuditError, match="non-unique action code"):
        actions_for_routes(extract_routes_from_source(source))
