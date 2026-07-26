from __future__ import annotations

import asyncio
import json
import zipfile
from pathlib import Path

from vango_harness.context import Identity, RunContext
from vango_harness.skills.installer import install_skill_from_archive, select_skill_archive_root
from vango_harness.skills.store import SkillStore
from vango_harness.skills.supply_chain import scan_skill_archive
from vango_harness.tools.builtins.skill_script import RunSkillScriptTool


def _skill_md(name: str, description: str = "Test skill") -> str:
    return "\n".join([
        "---",
        f"name: {name}",
        f"description: {description}",
        "---",
        "body",
    ])


def test_selects_top_level_skill_md_before_nested_child():
    root = select_skill_archive_root([
        "yejijisuan/caiwubiao/SKILL.md",
        "yejijisuan/SKILL.md",
        "yejijisuan/run.py",
    ])

    assert root.skill_md == "yejijisuan/SKILL.md"
    assert root.extract_prefix == "yejijisuan/"


def test_installs_multiskill_bundle_without_promoting_child_skill(tmp_path):
    archive = tmp_path / "yejijisuan.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        # Child appears first to reproduce the old P0 failure mode.
        z.writestr("yejijisuan/caiwubiao/SKILL.md", _skill_md("caiwubiao"))
        z.writestr("yejijisuan/SKILL.md", _skill_md("yejijisuan"))
        z.writestr("yejijisuan/run.py", "print('root')\n")

    skill = install_skill_from_archive(str(archive), str(tmp_path / "skills"))
    store = SkillStore([str(tmp_path / "skills")]).discover()

    assert skill.name == "yejijisuan"
    assert (tmp_path / "skills" / "custom" / "yejijisuan" / "run.py").exists()
    assert (tmp_path / "skills" / "custom" / "yejijisuan" / "caiwubiao" / "SKILL.md").exists()
    assert "yejijisuan" in store.names()
    assert "caiwubiao" not in store.names()


def test_installed_root_skill_not_overridden_by_nested_manifest(tmp_path):
    archive = tmp_path / "kh-expiry-assessment.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("kh-expiry-assessment/SKILL.md", _skill_md("kh-expiry-assessment"))
        z.writestr("kh-expiry-assessment/.work/run.py", "print('root')\n")
        z.writestr("kh-expiry-assessment/skills/kh-expiry-assessment/SKILL.md", _skill_md("kh-expiry-assessment"))

    install_skill_from_archive(
        str(archive),
        str(tmp_path / "skills"),
        install_options={
            "project": "baixingle",
            "package": "arkclaw-baixingle",
            "allowed_tools": ["run_skill_script"],
            "permission_codes": ["agent:baixingle:skill:run"],
            "metadata_vango": {
                "runtime": {
                    "entrypoints": {
                        "report": {"type": "python", "path": ".work/run.py", "cwd": "."}
                    }
                }
            },
        },
    )
    store = SkillStore([str(tmp_path / "skills")]).discover()
    installed = store.get("kh-expiry-assessment")
    nested_record = next(
        record for record in store.records()
        if record.relative_path == "custom/kh-expiry-assessment/skills/kh-expiry-assessment"
    )

    assert Path(installed.path) == tmp_path / "skills" / "custom" / "kh-expiry-assessment"
    assert nested_record.enabled is False
    assert nested_record.disabled_reason == "disabled_by_manifest"


def test_installs_arkclaw_agent_bundle_and_normalizes_project(tmp_path):
    archive = tmp_path / "near-expiry-policy.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("near-expiry-policy/.claude/skills/near-expiry-policy/SKILL.md", _skill_md("near-expiry-policy"))
        z.writestr("near-expiry-policy/.work/report.js", "console.log('ok')\n")
        z.writestr("near-expiry-policy/.work/package.json", '{"type":"module"}')

    skill = install_skill_from_archive(
        str(archive),
        str(tmp_path / "skills"),
        install_options={
            "project": "baixingle",
            "package": "arkclaw-baixingle",
            "allowed_tools": ["run_skill_script"],
            "permission_codes": ["agent:baixingle:skill:run"],
            "data_domains": ["baixingle.operations"],
            "risk_level": "medium",
            "sandbox_profile": "high_risk_isolated",
            "network_access": "none",
            "source_kind": "arkclaw",
        },
    )
    store = SkillStore([str(tmp_path / "skills")]).discover()
    installed = store.get("near-expiry-policy")

    assert skill.name == "near-expiry-policy"
    assert (tmp_path / "skills" / "custom" / "near-expiry-policy" / "SKILL.md").exists()
    assert (tmp_path / "skills" / "custom" / "near-expiry-policy" / ".work" / "report.js").exists()
    assert installed.project == "baixingle"
    assert installed.package == "arkclaw-baixingle"
    assert installed.permission_codes == ["agent:baixingle:skill:run"]


def test_supply_chain_scan_uses_selected_root_and_reviews_cmd(tmp_path):
    archive = tmp_path / "yb-medical-policy.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("yb-medical-policy/.claude/skills/yb-medical-policy/SKILL.md", _skill_md("yb-medical-policy"))
        z.writestr("yb-medical-policy/.work/build_report.cmd", "node build.js\n")

    scan = scan_skill_archive(
        archive,
        install_options={
            "project": "baixingle",
            "package": "arkclaw-baixingle",
            "allowed_tools": ["run_skill_script"],
            "permission_codes": ["agent:baixingle:skill:run"],
            "sandbox_profile": "high_risk_isolated",
            "network_access": "none",
        },
    )

    assert scan["blockers"] == []
    assert scan["manifest"]["name"] == "yb-medical-policy"
    assert scan["manifest"]["project"] == "baixingle"
    assert any(item["code"] == "review_executable_member" for item in scan["warnings"])


def test_openclaw_migration_downgrades_subprocess_static_scan_to_review(tmp_path):
    archive = tmp_path / "rs-skill.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("rs-skill/SKILL.md", _skill_md("rs-skill"))
        z.writestr("rs-skill/scripts/run.py", "import subprocess\nsubprocess.run(['python', '--version'])\n")

    scan = scan_skill_archive(
        archive,
        install_options={
            "project": "baixingle",
            "package": "arkclaw-baixingle",
            "allowed_tools": ["run_skill_script"],
            "permission_codes": ["agent:baixingle:skill:run"],
            "sandbox_profile": "high_risk_isolated",
            "network_access": "none",
            "source_kind": "arkclaw",
        },
    )

    assert not any(item["code"] == "static_process_spawn" for item in scan["blockers"])
    assert any(item["code"] == "static_process_spawn" for item in scan["warnings"])


def test_supply_chain_allows_approved_readonly_oracle_dbcfg(tmp_path):
    archive = tmp_path / "zl-warning-task.zip"
    dbcfg = {
        "host": "124.70.96.106",
        "port": 1521,
        "sid": "server",
        "user": "readonly_ai",
        "password": "enc:test-ciphertext",
        "schema": "xybxl",
    }
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("zl-warning-task/SKILL.md", _skill_md("zl-warning-task"))
        z.writestr("zl-warning-task/.work/dbcfg.json", json.dumps(dbcfg))

    scan = scan_skill_archive(
        archive,
        install_options={
            "project": "baixingle",
            "package": "arkclaw-baixingle",
            "source_kind": "arkclaw",
        },
        scan_policy={
            "approved_readonly_data_sources": {
                "baixingle-oracle-readonly": {
                    "project": "baixingle",
                    "type": "oracle",
                    "host": "124.70.96.106",
                    "port": 1521,
                    "sid": "server",
                    "user": "readonly_ai",
                    "schema": "xybxl",
                    "readonly": True,
                }
            }
        },
    )

    assert scan["blockers"] == []
    assert scan["data_source_scan"]["approved_readonly_count"] == 1
    assert any(item["code"] == "db_config_approved_readonly_data_source" for item in scan["warnings"])
    assert "enc:test-ciphertext" not in json.dumps(scan, ensure_ascii=False)


def test_supply_chain_scans_nested_dbcfg_sources(tmp_path):
    archive = tmp_path / "mt-platform-report.zip"
    dbcfg = {
        "oracle": {
            "user": "readonly_ai",
            "password": "enc:oracle-ciphertext",
            "connectString": "124.70.96.106:1521/server",
            "schema": "xybxl",
        },
        "mysql": {
            "host": "121.36.100.192",
            "port": 3316,
            "user": "partner",
            "password": "enc:mysql-ciphertext",
            "database": "oms",
        },
    }
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mt-platform-report/SKILL.md", _skill_md("mt-platform-report"))
        z.writestr("mt-platform-report/.work/dbcfg.json", json.dumps(dbcfg))

    scan = scan_skill_archive(
        archive,
        install_options={
            "project": "baixingle",
            "package": "arkclaw-baixingle",
            "source_kind": "arkclaw",
        },
        scan_policy={
            "approved_readonly_data_sources": {
                "baixingle-oracle-readonly": {
                    "project": "baixingle",
                    "type": "oracle",
                    "host": "124.70.96.106",
                    "port": 1521,
                    "sid": "server",
                    "user": "readonly_ai",
                    "schema": "xybxl",
                    "readonly": True,
                }
            }
        },
    )

    assert scan["data_source_scan"]["approved_readonly_count"] == 1
    assert scan["data_source_scan"]["blocked_count"] == 1
    assert any(
        item["code"] == "db_config_unapproved_data_source" and item["type"] == "mysql"
        for item in scan["blockers"]
    )
    dumped = json.dumps(scan, ensure_ascii=False)
    assert "enc:oracle-ciphertext" not in dumped
    assert "enc:mysql-ciphertext" not in dumped


def test_supply_chain_allows_registered_nested_oracle_and_mysql_dbcfg(tmp_path):
    archive = tmp_path / "mt-platform-report.zip"
    dbcfg = {
        "oracle": {
            "user": "readonly_ai",
            "password": "enc:oracle-ciphertext",
            "connectString": "124.70.96.106:1521/server",
            "schema": "xybxl",
        },
        "mysql": {
            "host": "121.36.100.192",
            "port": 3316,
            "user": "partner",
            "password": "enc:mysql-ciphertext",
            "database": "oms",
        },
    }
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mt-platform-report/SKILL.md", _skill_md("mt-platform-report"))
        z.writestr("mt-platform-report/.work/dbcfg.json", json.dumps(dbcfg))

    scan = scan_skill_archive(
        archive,
        install_options={
            "project": "baixingle",
            "package": "arkclaw-baixingle",
            "source_kind": "arkclaw",
        },
        scan_policy={
            "approved_readonly_data_sources": {
                "baixingle-oracle-readonly": {
                    "project": "baixingle",
                    "type": "oracle",
                    "host": "124.70.96.106",
                    "port": 1521,
                    "sid": "server",
                    "user": "readonly_ai",
                    "schema": "xybxl",
                    "readonly": True,
                },
                "baixingle-mysql-oms-readonly": {
                    "project": "baixingle",
                    "type": "mysql",
                    "host": "121.36.100.192",
                    "port": 3316,
                    "user": "partner",
                    "schema": "oms",
                    "readonly": True,
                },
            }
        },
    )

    assert scan["blockers"] == []
    assert scan["data_source_scan"]["approved_readonly_count"] == 2
    assert scan["data_source_scan"]["blocked_count"] == 0
    assert {item["type"] for item in scan["data_source_scan"]["findings"]} == {"oracle", "mysql"}
    dumped = json.dumps(scan, ensure_ascii=False)
    assert "enc:oracle-ciphertext" not in dumped
    assert "enc:mysql-ciphertext" not in dumped


def test_supply_chain_normalizes_oracle_jdbc_url_and_sid_or_service(tmp_path):
    archive = tmp_path / "jdbc-oracle.zip"
    dbcfg = {
        "oracle_jdbc": {
            "type": "oracle",
            "user": "readonly_ai",
            "password": "enc:oracle-ciphertext",
            "jdbcUrl": "jdbc:oracle:thin:@124.70.96.106:1521:server",
            "schema": "xybxl",
        },
        "oracle_sid_or_service": {
            "type": "oracle",
            "host": "124.70.96.106",
            "port": 1521,
            "sidOrService": "server",
            "user": "readonly_ai",
            "password": "enc:oracle-ciphertext-2",
            "schema": "xybxl",
        },
    }
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("jdbc-oracle/SKILL.md", _skill_md("jdbc-oracle"))
        z.writestr("jdbc-oracle/.work/dbcfg.json", json.dumps(dbcfg))

    scan = scan_skill_archive(
        archive,
        install_options={
            "project": "baixingle",
            "package": "arkclaw-baixingle",
            "source_kind": "arkclaw",
        },
        scan_policy={
            "approved_readonly_data_sources": {
                "baixingle-oracle-readonly": {
                    "project": "baixingle",
                    "type": "oracle",
                    "host": "124.70.96.106",
                    "port": 1521,
                    "sid": "server",
                    "user": "readonly_ai",
                    "schema": "xybxl",
                    "readonly": True,
                }
            }
        },
    )

    assert scan["blockers"] == []
    assert scan["data_source_scan"]["approved_readonly_count"] == 2
    findings = scan["data_source_scan"]["findings"]
    assert {item["sid"] for item in findings} == {"server"}
    assert {item["host"] for item in findings} == {"124.70.96.106"}
    dumped = json.dumps(scan, ensure_ascii=False)
    assert "enc:oracle-ciphertext" not in dumped
    assert "enc:oracle-ciphertext-2" not in dumped


def test_supply_chain_blocks_unapproved_or_plaintext_dbcfg(tmp_path):
    archive = tmp_path / "bad-db.zip"
    dbcfg = {
        "host": "10.0.0.1",
        "port": 1521,
        "sid": "server",
        "user": "readonly_ai",
        "password": "plain-password",
        "schema": "xybxl",
    }
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("bad-db/SKILL.md", _skill_md("bad-db"))
        z.writestr("bad-db/.work/dbcfg.json", json.dumps(dbcfg))

    scan = scan_skill_archive(
        archive,
        install_options={
            "project": "baixingle",
            "package": "arkclaw-baixingle",
            "source_kind": "arkclaw",
        },
        scan_policy={"approved_readonly_data_sources": []},
    )

    assert any(item["code"] == "db_config_plaintext_secret" for item in scan["blockers"])
    assert scan["data_source_scan"]["blocked_count"] == 1


def test_run_skill_script_declared_python_entrypoint_with_args(tmp_path):
    skill_dir = tmp_path / "skills" / "custom" / "ark-entry"
    work_dir = skill_dir / ".work"
    work_dir.mkdir(parents=True)
    (work_dir / "run.py").write_text(
        "import os, sys\nprint(os.environ['VANGO_PROJECT'] + ':' + ','.join(sys.argv[1:]))\n",
        encoding="utf-8",
    )
    (skill_dir / "SKILL.md").write_text(
        "\n".join([
            "---",
            "schema_version: 2",
            "name: ark-entry",
            "description: Entry skill",
            "version: 1.0.0",
            "project: baixingle",
            "allowed-tools: [run_skill_script]",
            "permission_codes: [agent:baixingle:skill:run]",
            "metadata:",
            "  vango:",
            "    project: baixingle",
            "    runtime:",
            "      entrypoints:",
            "        report:",
            "          type: python",
            "          path: .work/run.py",
            "          cwd: .work",
            "          timeout_s: 240",
            "---",
            "body",
        ]),
        encoding="utf-8",
    )
    store = SkillStore([str(tmp_path / "skills")]).discover()
    ctx = RunContext(
        run_id="r",
        thread_id="t",
        project="baixingle",
        identity=Identity(user_id="u", permissions=["agent:baixingle:skill:run"]),
    )
    ctx.state["active_skill"] = "ark-entry"
    ctx.state["allowed_tools"] = ["run_skill_script"]

    result = asyncio.run(RunSkillScriptTool(store).invoke({"entrypoint": "report", "args": ["2026", "07"]}, ctx))

    assert result.is_error is False
    assert result.content == "baixingle:2026,07"
    assert result.meta["entrypoint"] == "report"
    assert result.meta["entrypoint_path"] == ".work/run.py"
    assert result.meta["timeout_s"] == 240
