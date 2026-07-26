from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.gateway.permission_catalog import AGENT_PERMISSION_CATALOG  # noqa: E402
from app.gateway.tool_catalog import tool_names_for_permissions  # noqa: E402
from vango_harness.skills.manifest import parse_skill_manifest  # noqa: E402


DEFAULT_PROJECTS = ("baixingle", "yanchang", "biao", "jianyan")
EXPECTED_PACKAGE_IDS = {
    "baixingle": "arkclaw-baixingle",
    "yanchang": "builtin-yanchang",
    "biao": "builtin-biao",
    "jianyan": "builtin-jianyan",
}


@dataclass
class CheckResult:
    project: str
    check: str
    status: str
    message: str
    artifacts: list[str] = field(default_factory=list)
    metrics: dict[str, str | int | bool] = field(default_factory=dict)


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve())).replace("\\", "/")
    except ValueError:
        return str(path)


def _result(
    project: str,
    check: str,
    status: str,
    message: str,
    *,
    artifacts: Iterable[Path] = (),
    root: Path,
    metrics: dict[str, str | int | bool] | None = None,
) -> CheckResult:
    return CheckResult(project, check, status, message, [_rel(p, root) for p in artifacts], metrics or {})


def _pass(
    project: str,
    check: str,
    message: str,
    *,
    artifacts: Iterable[Path] = (),
    root: Path,
    metrics: dict[str, str | int | bool] | None = None,
) -> CheckResult:
    return _result(project, check, "pass", message, artifacts=artifacts, root=root, metrics=metrics)


def _fail(
    project: str,
    check: str,
    message: str,
    *,
    artifacts: Iterable[Path] = (),
    root: Path,
    metrics: dict[str, str | int | bool] | None = None,
) -> CheckResult:
    return _result(project, check, "fail", message, artifacts=artifacts, root=root, metrics=metrics)


def _warn(
    project: str,
    check: str,
    message: str,
    *,
    artifacts: Iterable[Path] = (),
    root: Path,
    metrics: dict[str, str | int | bool] | None = None,
) -> CheckResult:
    return _result(project, check, "warn", message, artifacts=artifacts, root=root, metrics=metrics)


def _load_yaml(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return data


def _load_json(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


def _skill_dir(root: Path, name: str) -> Path | None:
    candidates = [
        root / "skills" / name,
        root / "skills" / "custom" / name,
    ]
    for candidate in candidates:
        if (candidate / "SKILL.md").is_file():
            return candidate
    return None


def _enabled_packages_for_project(extensions: dict, project: str) -> list[dict]:
    packages = extensions.get("extensionPackages") or []
    return [
        item for item in packages
        if isinstance(item, dict)
        and item.get("enabled", True)
        and item.get("project") == project
    ]


def _permission_by_code(code: str):
    for item in AGENT_PERMISSION_CATALOG:
        if item.code == code:
            return item
    return None


def _check_project_config(root: Path, project: str, config: dict) -> list[CheckResult]:
    results: list[CheckResult] = []
    project_cfg = config.get(project)
    if not isinstance(project_cfg, dict):
        return [_fail(project, "project_config", "project config block is missing", artifacts=[root / "config.yaml"], root=root)]
    default_skill = str(project_cfg.get("default_skill") or "").strip()
    if not default_skill:
        return [_fail(project, "project_config", "default_skill is missing", artifacts=[root / "config.yaml"], root=root)]
    results.append(_pass(
        project,
        "project_config",
        "project config declares default_skill",
        artifacts=[root / "config.yaml"],
        root=root,
        metrics={"default_skill": default_skill},
    ))

    profiles = config.get("agent_profiles") or {}
    profile_cfg = profiles.get(project)
    if not isinstance(profile_cfg, dict):
        results.append(_fail(project, "agent_profile", "agent profile config is missing", artifacts=[root / "config.yaml"], root=root))
    else:
        results.append(_pass(project, "agent_profile", "agent profile config is present", artifacts=[root / "config.yaml"], root=root))
    return results


def _check_default_skill(root: Path, project: str, config: dict) -> list[CheckResult]:
    project_cfg = config.get(project) or {}
    default_skill = str(project_cfg.get("default_skill") or "").strip()
    if not default_skill:
        return []
    skill_dir = _skill_dir(root, default_skill)
    if skill_dir is None:
        return [_fail(project, "default_skill_manifest", f"default skill {default_skill!r} is missing", artifacts=[root / "skills"], root=root)]

    manifest_path = skill_dir / "SKILL.md"
    try:
        manifest = parse_skill_manifest(manifest_path.read_text(encoding="utf-8"), path=str(skill_dir), root=str(root))
    except Exception as exc:
        return [_fail(project, "default_skill_manifest", f"default skill manifest cannot be parsed: {exc}", artifacts=[manifest_path], root=root)]

    results: list[CheckResult] = []
    if manifest.name != default_skill:
        results.append(_fail(
            project,
            "default_skill_manifest",
            f"default skill manifest name {manifest.name!r} does not match {default_skill!r}",
            artifacts=[manifest_path],
            root=root,
        ))
    elif manifest.project != project:
        results.append(_fail(
            project,
            "default_skill_manifest",
            f"default skill project {manifest.project!r} does not match {project!r}",
            artifacts=[manifest_path],
            root=root,
        ))
    elif manifest.disabled_reason:
        results.append(_fail(
            project,
            "default_skill_manifest",
            f"default skill is disabled: {manifest.disabled_reason}",
            artifacts=[manifest_path],
            root=root,
        ))
    else:
        results.append(_pass(
            project,
            "default_skill_manifest",
            "default skill manifest is valid and project-scoped",
            artifacts=[manifest_path],
            root=root,
            metrics={"default_skill": default_skill},
        ))

    if manifest.allowed_tools:
        results.append(_pass(
            project,
            "default_skill_tools",
            "default skill declares allowed tools",
            artifacts=[manifest_path],
            root=root,
            metrics={"allowed_tools": " ".join(manifest.allowed_tools)},
        ))
    else:
        results.append(_warn(project, "default_skill_tools", "default skill does not declare allowed tools", artifacts=[manifest_path], root=root))
    return results


def _check_package(root: Path, project: str, config: dict, extensions: dict) -> list[CheckResult]:
    default_skill = str((config.get(project) or {}).get("default_skill") or "").strip()
    expected_package = EXPECTED_PACKAGE_IDS[project]
    packages = _enabled_packages_for_project(extensions, project)
    package = next((item for item in packages if item.get("id") == expected_package), None)
    if package is None:
        return [_fail(
            project,
            "extension_package",
            f"expected enabled package {expected_package!r} is missing",
            artifacts=[root / "extensions_config.json"],
            root=root,
            metrics={"available_packages": ",".join(str(p.get("id")) for p in packages)},
        )]

    results = [_pass(
        project,
        "extension_package",
        "expected project package is enabled",
        artifacts=[root / "extensions_config.json"],
        root=root,
        metrics={"package_id": expected_package},
    )]

    skills = set(package.get("skills") or [])
    tools = set(package.get("tools") or [])
    profiles = set(package.get("agent_profiles") or [])
    permissions = set(package.get("permission_codes") or [])
    skill_run_permission = f"agent:{project}:skill:run"

    if default_skill in skills:
        results.append(_pass(project, "package_default_skill", "package includes project default skill", artifacts=[root / "extensions_config.json"], root=root))
    else:
        results.append(_fail(project, "package_default_skill", f"package does not include default skill {default_skill!r}", artifacts=[root / "extensions_config.json"], root=root))

    if "run_skill_script" in tools:
        results.append(_pass(project, "package_script_tool", "package exposes run_skill_script", artifacts=[root / "extensions_config.json"], root=root))
    else:
        results.append(_fail(project, "package_script_tool", "package does not expose run_skill_script", artifacts=[root / "extensions_config.json"], root=root))

    if project in profiles:
        results.append(_pass(project, "package_agent_profile", "package is bound to the project agent profile", artifacts=[root / "extensions_config.json"], root=root))
    else:
        results.append(_fail(project, "package_agent_profile", "package is not bound to the project agent profile", artifacts=[root / "extensions_config.json"], root=root))

    if skill_run_permission in permissions:
        results.append(_pass(project, "package_skill_run_permission", "package declares project-scoped skill run permission", artifacts=[root / "extensions_config.json"], root=root))
    else:
        results.append(_fail(project, "package_skill_run_permission", f"package misses {skill_run_permission}", artifacts=[root / "extensions_config.json"], root=root))
    return results


def _check_permission_catalog(root: Path, project: str) -> list[CheckResult]:
    code = f"agent:{project}:skill:run"
    item = _permission_by_code(code)
    if item is None:
        return [_fail(project, "permission_catalog", f"{code} is missing from AGENT_PERMISSION_CATALOG", artifacts=[root / "app/gateway/permission_catalog.py"], root=root)]
    results: list[CheckResult] = []
    if item.project != project:
        results.append(_fail(project, "permission_catalog", f"{code} is mapped to project {item.project!r}", artifacts=[root / "app/gateway/permission_catalog.py"], root=root))
    elif "run_skill_script" not in item.tools:
        results.append(_fail(project, "permission_catalog", f"{code} does not grant run_skill_script", artifacts=[root / "app/gateway/permission_catalog.py"], root=root))
    elif "run_skill_script" not in tool_names_for_permissions([code]):
        results.append(_fail(project, "tool_catalog", f"{code} is not visible in tool catalog", artifacts=[root / "app/gateway/tool_catalog.py"], root=root))
    else:
        results.append(_pass(
            project,
            "permission_catalog",
            "project-scoped skill run permission grants run_skill_script",
            artifacts=[root / "app/gateway/permission_catalog.py", root / "app/gateway/tool_catalog.py"],
            root=root,
        ))

    if item.audit_level == "high" and item.sandbox_profile == "high_risk_isolated":
        results.append(_pass(project, "permission_runtime_policy", "skill script permission uses high audit and isolated sandbox policy", artifacts=[root / "app/gateway/permission_catalog.py"], root=root))
    else:
        results.append(_warn(
            project,
            "permission_runtime_policy",
            "skill script permission is not marked high audit + high_risk_isolated",
            artifacts=[root / "app/gateway/permission_catalog.py"],
            root=root,
            metrics={"audit_level": item.audit_level, "sandbox_profile": str(item.sandbox_profile)},
        ))
    return results


def _check_frontend_project_entry(root: Path, project: str) -> list[CheckResult]:
    chat_config = root / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "chat" / "config.ts"
    route_config = root / "web" / "apps" / "web-antd" / "src" / "router" / "routes" / "modules" / "vangoagent.ts"
    skill_install = root / "web" / "apps" / "web-antd" / "src" / "api" / "superagent" / "skill-install.ts"
    results: list[CheckResult] = []
    chat_text = chat_config.read_text(encoding="utf-8")
    route_text = route_config.read_text(encoding="utf-8")
    install_text = skill_install.read_text(encoding="utf-8")

    if f"key: '{project}'" in chat_text and f"path: '{project}'" in route_text and f"redirect: '/agent/{project}'" in route_text:
        results.append(_pass(project, "frontend_project_entry", "project is present in chat config and VangoAgent menu route", artifacts=[chat_config, route_config], root=root))
    else:
        results.append(_fail(project, "frontend_project_entry", "project is missing from chat config or VangoAgent menu route", artifacts=[chat_config, route_config], root=root))

    expected_package = EXPECTED_PACKAGE_IDS[project]
    has_project_param = "params.set('project', projectKey)" in install_text
    has_package_param = "params.set('package_id', packageId)" in install_text
    has_expected_package = expected_package in install_text or (expected_package.startswith("builtin-") and "return `builtin-${projectKey}`" in install_text)
    if has_project_param and has_package_param and has_expected_package:
        results.append(_pass(project, "frontend_skill_upload_context", "skill upload carries project and package_id context", artifacts=[skill_install], root=root))
    else:
        results.append(_fail(project, "frontend_skill_upload_context", "skill upload project/package_id context is incomplete", artifacts=[skill_install], root=root))
    return results


def _check_platform_ui(root: Path) -> list[CheckResult]:
    message_item = root / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "chat" / "MessageItem.vue"
    tool_card = root / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "chat" / "ToolCard.vue"
    timeline = root / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "chat" / "ExecutionTimeline.vue"
    results: list[CheckResult] = []
    message_text = message_item.read_text(encoding="utf-8")
    tool_text = tool_card.read_text(encoding="utf-8")
    timeline_text = timeline.read_text(encoding="utf-8")

    if "sa-skill-used" in message_text and "activeSkill" in message_text:
        results.append(_pass("_platform", "used_skill_ui", "message UI renders used skill badge", artifacts=[message_item], root=root))
    else:
        results.append(_fail("_platform", "used_skill_ui", "message UI used skill badge is missing", artifacts=[message_item], root=root))

    if "run trace" in tool_text and "runId" in tool_text and "@trace" in timeline_text:
        results.append(_pass("_platform", "trace_ui", "tool timeline exposes run trace link", artifacts=[tool_card, timeline], root=root))
    else:
        results.append(_fail("_platform", "trace_ui", "tool timeline trace link is missing", artifacts=[tool_card, timeline], root=root))
    return results


def collect_results(root: Path, projects: Iterable[str] = DEFAULT_PROJECTS) -> list[CheckResult]:
    root = root.resolve()
    config = _load_yaml(root / "config.yaml")
    extensions = _load_json(root / "extensions_config.json")

    results: list[CheckResult] = []
    for project in projects:
        if project not in EXPECTED_PACKAGE_IDS:
            results.append(_fail(project, "project_known", "project is not in the regression allowlist", root=root))
            continue
        results.extend(_check_project_config(root, project, config))
        results.extend(_check_default_skill(root, project, config))
        results.extend(_check_package(root, project, config, extensions))
        results.extend(_check_permission_catalog(root, project))
        results.extend(_check_frontend_project_entry(root, project))
    results.extend(_check_platform_ui(root))
    return results


def _print_results(results: list[CheckResult]) -> None:
    for item in results:
        prefix = {"pass": "PASS", "warn": "WARN", "fail": "FAIL"}[item.status]
        print(f"[{prefix}] {item.project}::{item.check} - {item.message}")
        if item.metrics:
            metrics = ", ".join(f"{k}={v}" for k, v in item.metrics.items())
            print(f"       metrics: {metrics}")
        if item.artifacts:
            print(f"       artifacts: {', '.join(item.artifacts)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check four-project VangoAgent skill capability consistency.")
    parser.add_argument("--root", default=str(ROOT), help="vangoagent repository root")
    parser.add_argument("--projects", nargs="*", default=list(DEFAULT_PROJECTS), help="project keys to check")
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")
    args = parser.parse_args(argv)

    results = collect_results(Path(args.root), args.projects)
    if args.json:
        print(json.dumps([asdict(item) for item in results], ensure_ascii=False, indent=2))
    else:
        _print_results(results)
    return 1 if any(item.status == "fail" for item in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
