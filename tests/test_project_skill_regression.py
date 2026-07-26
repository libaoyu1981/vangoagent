from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_regression_module():
    path = REPO_ROOT / "scripts" / "project_skill_regression.py"
    spec = importlib.util.spec_from_file_location("project_skill_regression", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_four_projects_meet_shared_skill_capability_gate():
    regression = _load_regression_module()

    results = regression.collect_results(REPO_ROOT)

    failures = [item for item in results if item.status == "fail"]
    assert not failures, "\n".join(f"{item.project}::{item.check}: {item.message}" for item in failures)

    projects = {"baixingle", "yanchang", "biao", "jianyan"}
    checks_by_project = {
        project: {item.check for item in results if item.project == project and item.status == "pass"}
        for project in projects
    }
    required_checks = {
        "project_config",
        "agent_profile",
        "default_skill_manifest",
        "extension_package",
        "package_default_skill",
        "package_script_tool",
        "package_agent_profile",
        "package_skill_run_permission",
        "permission_catalog",
        "frontend_project_entry",
        "frontend_skill_upload_context",
    }
    for project in projects:
        assert required_checks <= checks_by_project[project]

    platform_passes = {item.check for item in results if item.project == "_platform" and item.status == "pass"}
    assert {"used_skill_ui", "trace_ui"} <= platform_passes
