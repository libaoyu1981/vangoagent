from pathlib import Path

from fastapi.testclient import TestClient

import app.gateway.main as main
from vango_harness.context import Identity


def _ident(roles, permissions):
    return Identity(user_id="u1", channel_user_id="u1", roles=list(roles), permissions=list(permissions))


def _patch_identity(monkeypatch, ident):
    async def _fake(request, fallback_user="demo-user"):
        return ident

    monkeypatch.setattr(main, "_identity", _fake)


def _force_permission_mode(monkeypatch):
    monkeypatch.setattr(main, "_AUTHZ_SOURCE", "yudao_permissions")
    monkeypatch.setattr(main, "_AUTHZ_FAIL_CLOSED", True)


def test_admin_skill_catalog_exposes_records_without_absolute_paths(monkeypatch):
    _patch_identity(monkeypatch, _ident(["admin"], ["*"]))

    resp = TestClient(main.app).get("/v1/admin/extensions/skills")

    assert resp.status_code == 200
    rows = resp.json()["data"]
    assert any(row["name"] == "biao-assistant" for row in rows)
    assert all(not Path(row["path"]).is_absolute() for row in rows if row.get("path"))
    assert all("token" not in str(row).lower() for row in rows)


def test_user_skill_catalog_filters_by_project_and_rbac(monkeypatch):
    _force_permission_mode(monkeypatch)
    _patch_identity(monkeypatch, _ident(
        ["viewer"],
        ["agent:biao:notice:search", "agent:biao:notice:report", "agent:system:skill:activate"],
    ))

    resp = TestClient(main.app).get("/v1/extensions/skills", params={"project": "biao"})

    assert resp.status_code == 200
    names = {row["name"] for row in resp.json()["data"]}
    assert "biao-assistant" in names
    assert "yanchang-assistant" not in names


def test_user_package_catalog_follows_visible_skills(monkeypatch):
    _force_permission_mode(monkeypatch)
    _patch_identity(monkeypatch, _ident(
        ["viewer"],
        ["agent:biao:notice:search", "agent:biao:notice:report", "agent:system:skill:activate"],
    ))

    resp = TestClient(main.app).get("/v1/extensions/packages", params={"project": "biao"})

    assert resp.status_code == 200
    package_ids = {row["id"] for row in resp.json()["data"]}
    assert "builtin-biao" in package_ids
    assert "builtin-yanchang" not in package_ids
    assert all(row["permissions_are_grants"] is False for row in resp.json()["data"])


def test_baixingle_profile_skill_and_package_are_visible(monkeypatch):
    _force_permission_mode(monkeypatch)
    _patch_identity(monkeypatch, _ident(
        ["analyst"],
        ["agent:baixingle:skill:run", "agent:system:skill:activate"],
    ))

    skills = TestClient(main.app).get(
        "/v1/extensions/skills",
        params={"project": "baixingle", "profile_key": "baixingle"},
    )
    packages = TestClient(main.app).get(
        "/v1/extensions/packages",
        params={"project": "baixingle", "profile_key": "baixingle"},
    )

    assert skills.status_code == 200
    assert packages.status_code == 200
    assert "baixingle-assistant" in {row["name"] for row in skills.json()["data"]}
    assert "arkclaw-baixingle" in {row["id"] for row in packages.json()["data"]}


def test_project_skill_capability_standard_for_all_projects(monkeypatch):
    _force_permission_mode(monkeypatch)
    permissions_by_project = {
        "biao": [
            "agent:biao:notice:search",
            "agent:biao:notice:report",
            "agent:biao:notice:budget",
            "agent:biao:skill:run",
            "agent:system:skill:activate",
        ],
        "yanchang": [
            "agent:yanchang:weighbill:read",
            "agent:yanchang:plan:read",
            "agent:yanchang:skill:run",
            "agent:system:skill:activate",
        ],
        "jianyan": [
            "agent:jianyan:analysis:run",
            "agent:jianyan:skill:run",
            "agent:system:skill:activate",
        ],
        "baixingle": [
            "agent:baixingle:skill:run",
            "agent:system:skill:activate",
        ],
    }
    defaults = {
        "biao": ("biao-assistant", "builtin-biao"),
        "yanchang": ("yanchang-assistant", "builtin-yanchang"),
        "jianyan": ("jianyan-analysis", "builtin-jianyan"),
        "baixingle": ("baixingle-rag-demo", "arkclaw-baixingle"),
    }
    client = TestClient(main.app)

    for project, permissions in permissions_by_project.items():
        _patch_identity(monkeypatch, _ident(["analyst"], permissions))
        skill_name, package_id = defaults[project]

        skills = client.get("/v1/extensions/skills", params={"project": project, "profile_key": project})
        packages = client.get("/v1/extensions/packages", params={"project": project, "profile_key": project})
        tools = client.get("/v1/agent/tool-catalog", params={"project": project, "profile_key": project})

        assert skills.status_code == 200
        assert packages.status_code == 200
        assert tools.status_code == 200
        assert skill_name in {row["name"] for row in skills.json()["data"]}
        assert package_id in {row["id"] for row in packages.json()["data"]}
        assert any(row["tool_name"] == "activate_skill" for row in tools.json()["data"])
        if f"agent:{project}:skill:run" in permissions:
            assert any(row["tool_name"] == "run_skill_script" for row in tools.json()["data"])


def test_project_skill_install_options_are_not_baixingle_special_case():
    expected_package = {
        "biao": "builtin-biao",
        "yanchang": "builtin-yanchang",
        "jianyan": "builtin-jianyan",
        "baixingle": "arkclaw-baixingle",
    }

    for project, package_id in expected_package.items():
        options = main._skill_install_options(project)
        assert options["project"] == project
        assert options["package"] == package_id
        assert options["permission_codes"] == [f"agent:{project}:skill:run"]
        assert options["allowed_tools"] == ["run_skill_script"]


def test_shared_skill_script_permission_is_project_scoped(monkeypatch):
    _force_permission_mode(monkeypatch)
    _patch_identity(monkeypatch, _ident(
        ["analyst"],
        ["agent:baixingle:skill:run", "agent:system:skill:activate"],
    ))

    resp = TestClient(main.app).get("/v1/agent/tool-catalog", params={"project": "biao"})

    assert resp.status_code == 200
    tool_names = {row["tool_name"] for row in resp.json()["data"]}
    assert "run_skill_script" not in tool_names


def test_profiles_include_available_skills_and_packages(monkeypatch):
    _force_permission_mode(monkeypatch)
    _patch_identity(monkeypatch, _ident(
        ["viewer"],
        ["agent:biao:notice:search", "agent:biao:notice:report", "agent:system:skill:activate"],
    ))

    resp = TestClient(main.app).get("/v1/agent/profiles")

    assert resp.status_code == 200
    biao = {row["key"]: row for row in resp.json()["data"]}["biao"]
    assert "biao-assistant" in biao["available_skill_names"]
    assert "builtin-biao" in biao["available_extension_packages"]


def test_tool_catalog_includes_related_skills(monkeypatch):
    _force_permission_mode(monkeypatch)
    _patch_identity(monkeypatch, _ident(
        ["viewer"],
        ["agent:biao:notice:search", "agent:system:skill:activate"],
    ))

    resp = TestClient(main.app).get("/v1/agent/tool-catalog", params={"project": "biao"})

    assert resp.status_code == 200
    search = next(row for row in resp.json()["data"] if row["tool_name"] == "notice_search")
    assert "biao-assistant" in search["related_skills"]


def test_extension_package_permissions_do_not_modify_tool_permission_map():
    assert "builtin-biao" not in main._TOOL_PERMISSIONS
    assert "builtin-yanchang" not in main._TOOL_PERMISSIONS
