import json
from pathlib import Path

from vango_harness.extensions import ExtensionPackageRegistry
from vango_harness.skills.store import SkillStore


def _skill(root: Path, name: str, project: str = "biao") -> None:
    path = root / name / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text(
        "\n".join([
            "---",
            f"name: {name}",
            "description: Test skill",
            f"project: {project}",
            "allowed-tools: [notice_search]",
            "---",
            "body",
        ]),
        encoding="utf-8",
    )


def test_explicit_extension_package_sets_package_status(tmp_path):
    _skill(tmp_path / "skills", "biao-test")
    cfg = tmp_path / "extensions_config.json"
    cfg.write_text(
        json.dumps({
            "extensionPackages": [
                {
                    "id": "builtin-biao",
                    "display_name": "Biao",
                    "project": "biao",
                    "enabled": False,
                    "skills": ["biao-test"],
                    "permission_codes": ["agent:biao:notice:search"],
                }
            ]
        }),
        encoding="utf-8",
    )
    store = SkillStore([str(tmp_path / "skills")]).discover()

    registry = ExtensionPackageRegistry.from_file(cfg, skill_store=store, project_keys=["biao"], profile_keys=["biao"])

    assert registry.admin_packages()[0]["enabled"] is False
    assert store.package_enabled("builtin-biao") is False
    assert registry.admin_packages()[0]["permissions_are_grants"] is False


def test_auto_package_view_when_config_has_no_extension_packages(tmp_path):
    _skill(tmp_path / "skills", "biao-test")
    cfg = tmp_path / "extensions_config.json"
    cfg.write_text(json.dumps({"servers": [{"name": "biao", "project": "biao"}]}), encoding="utf-8")
    store = SkillStore([str(tmp_path / "skills")]).discover()

    registry = ExtensionPackageRegistry.from_file(cfg, skill_store=store, project_keys=["biao"], profile_keys=["biao"])
    row = registry.admin_packages()[0]

    assert row["id"] == "builtin-biao"
    assert row["skills"] == ["biao-test"]
    assert row["mcp_servers"] == ["biao"]
    assert row["permissions_are_grants"] is False

