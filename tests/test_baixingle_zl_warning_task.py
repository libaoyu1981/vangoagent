from __future__ import annotations

import re
from pathlib import Path

import yaml
from openpyxl import load_workbook


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SKILL_ROOT = PROJECT_ROOT / "skills" / "custom" / "zl-warning-task"


def _frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    assert match, f"missing frontmatter: {path}"
    data = yaml.safe_load(match.group(1))
    assert isinstance(data, dict)
    return data


def test_zl_warning_task_installed_with_vango_entrypoint_and_assets():
    assert (SKILL_ROOT / "SKILL.md").is_file()
    assert (SKILL_ROOT / ".work" / "confirm_warning_task.py").is_file()
    assert (SKILL_ROOT / ".work" / "warning_task_export.py").is_file()
    assert (SKILL_ROOT / ".work" / "dbcfg.json").is_file()

    meta = _frontmatter(SKILL_ROOT / "SKILL.md")
    assert meta["project"] == "baixingle"
    assert meta["package"] == "arkclaw-baixingle"
    assert meta["scope"] == "project"
    assert meta["allowed-tools"] == ["run_skill_script"]
    assert meta["permission_codes"] == ["agent:baixingle:skill:run"]

    vango = meta["metadata"]["vango"]
    assert vango["source_kind"] == "arkclaw_fat_bundle"
    assert vango["arkclaw_agent_dir"] == "zlAgent"
    assert vango["runtime"]["entrypoints"]["confirm"] == {
        "type": "python",
        "path": ".work/confirm_warning_task.py",
        "cwd": ".",
    }

    ref_files = list((SKILL_ROOT / "参考数据").glob("*.xlsx"))
    output_files = list((SKILL_ROOT / "导出结果").glob("*.xlsx"))
    assert any("6月" in item.name and "任务" in item.name for item in ref_files)
    assert output_files


def test_zl_warning_task_live_output_workbook_shape():
    candidates = list((SKILL_ROOT / "导出结果").glob("*7.1*.xlsx"))
    assert candidates, "missing live zl warning task output workbook"
    workbook = max(candidates, key=lambda item: item.stat().st_mtime)

    wb = load_workbook(workbook, read_only=True, data_only=False)
    assert wb.sheetnames == ["底表", "确定版", "任务数据"]

    bottom, confirmed, task_data = wb.worksheets
    assert bottom.max_row >= 200
    assert bottom.max_column >= 30
    assert confirmed.max_row >= 200
    assert confirmed.max_column >= 8
    assert task_data.max_row >= 8
    assert task_data.max_column >= 10
    assert bottom["A1"].value == "门店编号"
