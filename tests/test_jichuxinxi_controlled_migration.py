from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
WRAPPER_SOURCE = REPO_ROOT / "skills" / "custom" / "jichuxinxi" / ".work" / "run_jichuxinxi_stage1.py"
REGRESSION_PATH = REPO_ROOT / "scripts" / "baixingle_p0_regression.py"


def _load_regression_module():
    spec = importlib.util.spec_from_file_location("baixingle_p0_regression_for_jichuxinxi_tests", REGRESSION_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write(path: Path, text: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _copy_wrapper_skill(tmp_path: Path, *, native_exit: int = 0) -> Path:
    skill = tmp_path / "skills" / "custom" / "jichuxinxi"
    wrapper = skill / ".work" / "run_jichuxinxi_stage1.py"
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(WRAPPER_SOURCE, wrapper)
    native = f"""
from pathlib import Path
import os
import sys
root = Path(os.environ["HR_ROOT"])
(root / "样表" / "任务样表.xlsx").write_text("changed-by-native", encoding="utf-8")
(root / "临时表").mkdir(parents=True, exist_ok=True)
(root / "临时表" / "业绩表合并.xls").write_text("merged", encoding="utf-8")
(root / "校对报告.txt").write_text("report", encoding="utf-8")
sys.exit({native_exit})
"""
    _write(skill / "scripts" / "run_report.py", native)
    _write(skill / "scripts" / "run_revalidate.py", native)
    return skill


def _hr_root(tmp_path: Path, *, manifest_overrides: dict | None = None) -> Path:
    root = tmp_path / "hr_root"
    manifest = {
        "project": "baixingle",
        "data_domain": "baixingle.hr_payroll",
        "period": "2026-06",
        "dataset_kind": "synthetic",
        "approval_id": "SYNTHETIC-TEST",
        "contains_real_personal_data": False,
        "retention_days": 1,
        "allowed_skills": ["jichuxinxi"],
        "stage2_allowed": False,
        "created_by": "pytest",
        "created_at": "2026-07-09T00:00:00+08:00",
    }
    manifest.update(manifest_overrides or {})
    _write(root / "manifest.json", json.dumps(manifest, ensure_ascii=False))
    _write(root / "样表" / "任务样表.xlsx", "original-task")
    return root


def _run_wrapper(skill: Path, args: list[str], *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    child_env = dict(os.environ)
    child_env["PYTHONIOENCODING"] = "utf-8"
    child_env.update(env or {})
    return subprocess.run(
        [sys.executable, str(skill / ".work" / "run_jichuxinxi_stage1.py"), *args],
        cwd=str(skill),
        env=child_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )


def _result_json(proc: subprocess.CompletedProcess[str]) -> dict:
    match = re.search(r"VANGO_SKILL_RESULT_JSON:\s*(\{.*\})", f"{proc.stdout}\n{proc.stderr}", re.S)
    assert match, f"missing VANGO_SKILL_RESULT_JSON\nstdout={proc.stdout}\nstderr={proc.stderr}"
    return json.loads(match.group(1))


def test_wrapper_fails_closed_without_hr_root(tmp_path):
    skill = _copy_wrapper_skill(tmp_path)

    proc = _run_wrapper(skill, ["run", "--period", "2026-06"])
    result = _result_json(proc)

    assert proc.returncode != 0
    assert result["status"] == "failed_closed"
    assert result["stage2_unlock"] is False
    assert "HR_ROOT is required" in result["error"]


def test_wrapper_rejects_real_personal_data_manifest(tmp_path):
    skill = _copy_wrapper_skill(tmp_path)
    root = _hr_root(tmp_path, manifest_overrides={"contains_real_personal_data": True})

    proc = _run_wrapper(skill, ["run", "--period", "2026-06", "--hr-root", str(root)])
    result = _result_json(proc)

    assert proc.returncode != 0
    assert result["status"] == "failed_closed"
    assert result["stage2_unlock"] is False
    assert "contains_real_personal_data" in result["error"]
    assert not (root / "审核" / "review_202606.json").exists()


def test_wrapper_blocks_when_task_workbook_is_locked(tmp_path):
    skill = _copy_wrapper_skill(tmp_path)
    root = _hr_root(tmp_path)
    lock = root / ".locks" / "任务样表.2026-06.lock"
    _write(lock, json.dumps({"run_id": "existing-run", "expires_at": 4_102_444_800}))

    proc = _run_wrapper(skill, ["run", "--period", "2026-06", "--hr-root", str(root)])
    result = _result_json(proc)

    assert proc.returncode != 0
    assert result["status"] == "failed_closed"
    assert "lock exists" in result["error"]
    assert lock.exists()


def test_wrapper_success_writes_pending_review_and_backups(tmp_path):
    skill = _copy_wrapper_skill(tmp_path)
    root = _hr_root(tmp_path)

    proc = _run_wrapper(skill, ["run", "--period", "2026-06", "--hr-root", str(root), "--run-id", "pytest-run"])
    result = _result_json(proc)

    assert proc.returncode == 0
    assert result["status"] == "pending_review"
    assert result["requires_human_review"] is True
    assert result["stage2_unlock"] is False
    assert result["stage2_skill"] == "yejijisuan"
    review = json.loads((root / "审核" / "review_202606.json").read_text(encoding="utf-8"))
    assert review["status"] == "pending_review"
    assert review["stage2_unlock"] is False
    assert (root / "备份" / "pytest-run" / "before" / "样表" / "任务样表.xlsx").is_file()
    assert (root / "备份" / "pytest-run" / "after" / "样表" / "任务样表.xlsx").is_file()
    assert (root / "备份" / "pytest-run" / "native.stdout.log").is_file()
    assert not (root / ".locks" / "任务样表.2026-06.lock").exists()


def test_wrapper_rolls_back_when_native_script_fails(tmp_path):
    skill = _copy_wrapper_skill(tmp_path, native_exit=7)
    root = _hr_root(tmp_path)

    proc = _run_wrapper(skill, ["run", "--period", "2026-06", "--hr-root", str(root), "--run-id", "pytest-fail"])
    result = _result_json(proc)

    assert proc.returncode != 0
    assert result["status"] == "failed_closed"
    assert result["stage2_unlock"] is False
    assert (root / "样表" / "任务样表.xlsx").read_text(encoding="utf-8") == "original-task"
    assert not (root / "临时表" / "业绩表合并.xls").exists()
    assert (root / "备份" / "pytest-fail" / "before" / "样表" / "任务样表.xlsx").is_file()
    audit = (root / "审核" / "audit_jichuxinxi.jsonl").read_text(encoding="utf-8")
    assert "hr_payroll.rollback_completed" in audit


def test_regression_check_covers_manifest_wrapper_and_fail_closed(tmp_path):
    skill = _copy_wrapper_skill(tmp_path)
    root = tmp_path
    _write(
        skill / "SKILL.md",
        "\n".join([
            "project: baixingle",
            "package: arkclaw-baixingle",
            "agent:baixingle:skill:run",
            "baixingle.hr_payroll",
            "stage1_run",
            "stage1_revalidate",
            "run_jichuxinxi_stage1.py",
            "customer_demo_default: false",
            "requires_human_review: true",
            "stage2_unlock: false",
            "不得自动触发本 skill",
            "严禁调用、建议调用或自动触发 `yejijisuan`",
        ]),
    )
    for rel in ["_core.py", "_build.py", "_report.py", "_revalidate.py", "文档/执行流程提示词.md"]:
        _write(skill / rel)

    regression = _load_regression_module()
    results = regression.check_jichuxinxi(root)

    assert all(item.status == "pass" for item in results)
    assert {item.check for item in results} == {"inputs", "manifest", "wrapper", "fail_closed"}
