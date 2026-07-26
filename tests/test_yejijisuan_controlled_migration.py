from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from vango_harness.context import Identity, RunContext
from vango_harness.skills.registry import visible_skills
from vango_harness.skills.store import SkillStore
from vango_harness.tools.background_jobs import BackgroundJobManager
from vango_harness.tools.builtins.skill_script import RunSkillScriptTool


REPO_ROOT = Path(__file__).resolve().parents[1]
WRAPPER_SOURCE = REPO_ROOT / "skills" / "custom" / "yejijisuan" / ".work" / "run_yejijisuan_stage2.py"
REGRESSION_PATH = REPO_ROOT / "scripts" / "baixingle_p0_regression.py"


def _load_regression_module():
    spec = importlib.util.spec_from_file_location("baixingle_p0_regression_for_yejijisuan_tests", REGRESSION_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write(path: Path, text: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _copy_wrapper_skill(tmp_path: Path, *, native_exit: int = 0) -> Path:
    skill = tmp_path / "skills" / "custom" / "yejijisuan"
    wrapper = skill / ".work" / "run_yejijisuan_stage2.py"
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(WRAPPER_SOURCE, wrapper)
    native = f"""
from pathlib import Path
import os
import sys
root = Path(os.environ["DATA_ROOT"])
(root / "样表" / "任务样表.xlsx").write_text("changed-by-stage2", encoding="utf-8")
(root / "临时表" / "业绩表合并.xls").write_text("merged-stage2", encoding="utf-8")
print("[Step 1] xiaoshoushuju")
print("  ✓ run_pipeline.py: 完成")
sys.exit({native_exit})
"""
    _write(skill / "run.py", native)
    return skill


def _data_root(tmp_path: Path, *, manifest_overrides: dict | None = None,
               review_overrides: dict | None = None, with_assets: bool = True) -> Path:
    root = tmp_path / "data_root"
    manifest = {
        "project": "baixingle",
        "data_domain": "baixingle.hr_payroll",
        "period": "2026-06",
        "dataset_kind": "synthetic",
        "approval_id": "SYNTHETIC-STAGE2-TEST",
        "contains_real_personal_data": False,
        "retention_days": 1,
        "allowed_skills": ["jichuxinxi", "yejijisuan"],
        "stage2_allowed": True,
        "created_by": "pytest",
        "created_at": "2026-07-09T00:00:00+08:00",
    }
    manifest.update(manifest_overrides or {})
    _write(root / "manifest.json", json.dumps(manifest, ensure_ascii=False))
    review = {
        "skill": "jichuxinxi",
        "period": "2026-06",
        "stage": "jichuxinxi",
        "status": "approved",
        "reviewer_id": "reviewer-1",
        "approved_at": "2026-07-09T10:00:00+08:00",
        "reviewed_artifact_hashes": ["sha256:task"],
        "approval_comment": "synthetic approved",
        "acknowledgement": True,
    }
    review.update(review_overrides or {})
    _write(root / "审核" / "review_202606.json", json.dumps(review, ensure_ascii=False))
    if with_assets:
        _write(root / "样表" / "任务样表.xlsx", "original-task")
        _write(root / "临时表" / "业绩表合并.xls", "original-merged")
        _write(root / "基础数据表" / "工资核算相关数据表.xlsx", "payroll")
        _write(root / "基础数据表" / "绩效.xlsx", "performance")
    return root


def _run_wrapper(skill: Path, args: list[str], *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    child_env = dict(os.environ)
    child_env["PYTHONIOENCODING"] = "utf-8"
    child_env.update(env or {})
    return subprocess.run(
        [sys.executable, str(skill / ".work" / "run_yejijisuan_stage2.py"), *args],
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


def _stage2_args(root: Path, *extra: str) -> list[str]:
    return [
        "run",
        "--period",
        "2026-06",
        "--data-root",
        str(root),
        "--trigger",
        "审核已通过，执行阶段二",
        *extra,
    ]


def test_wrapper_fails_closed_without_data_root(tmp_path):
    skill = _copy_wrapper_skill(tmp_path)

    proc = _run_wrapper(skill, ["run", "--period", "2026-06", "--trigger", "审核已通过，执行阶段二"])
    result = _result_json(proc)

    assert proc.returncode != 0
    assert result["status"] == "failed_closed"
    assert "DATA_ROOT is required" in result["error"]


def test_wrapper_rejects_missing_explicit_stage2_trigger(tmp_path):
    skill = _copy_wrapper_skill(tmp_path)
    root = _data_root(tmp_path)

    proc = _run_wrapper(skill, ["run", "--period", "2026-06", "--data-root", str(root), "算绩效"])
    result = _result_json(proc)

    assert proc.returncode != 0
    assert result["status"] == "failed_closed"
    assert "explicit stage-2 trigger" in result["error"]


def test_wrapper_rejects_missing_approved_review(tmp_path):
    skill = _copy_wrapper_skill(tmp_path)
    root = _data_root(tmp_path, review_overrides={"status": "pending_review"})

    proc = _run_wrapper(skill, _stage2_args(root))
    result = _result_json(proc)

    assert proc.returncode != 0
    assert result["status"] == "failed_closed"
    assert "review status must be approved" in result["error"]


def test_wrapper_rejects_missing_compliant_assets(tmp_path):
    skill = _copy_wrapper_skill(tmp_path)
    root = _data_root(tmp_path, with_assets=False)

    proc = _run_wrapper(skill, _stage2_args(root))
    result = _result_json(proc)

    assert proc.returncode != 0
    assert result["status"] == "failed_closed"
    assert "missing controlled stage-2 assets" in result["error"]


def test_wrapper_blocks_when_task_workbook_is_locked(tmp_path):
    skill = _copy_wrapper_skill(tmp_path)
    root = _data_root(tmp_path)
    lock = root / ".locks" / "任务样表.2026-06.lock"
    _write(lock, json.dumps({"run_id": "existing-run", "expires_at": 4_102_444_800}))

    proc = _run_wrapper(skill, _stage2_args(root))
    result = _result_json(proc)

    assert proc.returncode != 0
    assert result["status"] == "failed_closed"
    assert "lock exists" in result["error"]
    assert lock.exists()


def test_wrapper_success_writes_stage2_succeeded_and_backups(tmp_path):
    skill = _copy_wrapper_skill(tmp_path)
    root = _data_root(tmp_path)

    proc = _run_wrapper(skill, _stage2_args(root, "--run-id", "pytest-stage2"))
    result = _result_json(proc)

    assert proc.returncode == 0
    assert result["status"] == "stage2_succeeded"
    assert result["customer_demo_default"] is False
    assert result["reviewer_id"] == "reviewer-1"
    stage2 = json.loads((root / "审核" / "stage2_202606.json").read_text(encoding="utf-8"))
    assert stage2["status"] == "stage2_succeeded"
    assert (root / "备份" / "pytest-stage2" / "before" / "样表" / "任务样表.xlsx").is_file()
    assert (root / "备份" / "pytest-stage2" / "after" / "样表" / "任务样表.xlsx").is_file()
    assert (root / "备份" / "pytest-stage2" / "native.stdout.log").is_file()
    assert not (root / ".locks" / "任务样表.2026-06.lock").exists()


def test_wrapper_rolls_back_when_native_script_fails(tmp_path):
    skill = _copy_wrapper_skill(tmp_path, native_exit=9)
    root = _data_root(tmp_path)

    proc = _run_wrapper(skill, _stage2_args(root, "--run-id", "pytest-stage2-fail"))
    result = _result_json(proc)

    assert proc.returncode != 0
    assert result["status"] == "failed_closed"
    assert (root / "样表" / "任务样表.xlsx").read_text(encoding="utf-8") == "original-task"
    assert (root / "临时表" / "业绩表合并.xls").read_text(encoding="utf-8") == "original-merged"
    stage2 = json.loads((root / "审核" / "stage2_202606.json").read_text(encoding="utf-8"))
    assert stage2["status"] == "stage2_failed"
    audit = (root / "审核" / "audit_yejijisuan.jsonl").read_text(encoding="utf-8")
    assert "hr_payroll.rollback_completed" in audit
    assert "hr_payroll.stage2_failed" in audit


def test_background_entrypoint_runs_controlled_stage2_success(tmp_path):
    skill = _copy_wrapper_skill(tmp_path)
    root = _data_root(tmp_path)
    _write(
        skill / "SKILL.md",
        "\n".join([
            "---",
            "name: yejijisuan",
            "description: controlled stage2",
            "project: baixingle",
            "package: arkclaw-baixingle",
            "allowed-tools: [run_skill_script]",
            "permission_codes: [agent:baixingle:hr-payroll:stage2-run]",
            "metadata:",
            "  vango:",
            "    project: baixingle",
            "    runtime:",
            "      entrypoints:",
            "        stage2_run:",
            "          type: python",
            "          path: .work/run_yejijisuan_stage2.py",
            "          cwd: .",
            "          timeout_s: 30",
            "          background: true",
            "          default_args: [run]",
            "---",
            "body",
        ]),
    )
    store = SkillStore([str(tmp_path / "skills")]).discover()
    manager = BackgroundJobManager()
    ctx = RunContext(
        run_id="run-bg",
        thread_id="thread-bg",
        project="baixingle",
        identity=Identity(user_id="user-bg", permissions=["agent:baixingle:hr-payroll:stage2-run"]),
    )
    ctx.state["active_skill"] = "yejijisuan"
    ctx.state["allowed_tools"] = ["run_skill_script"]
    tool = RunSkillScriptTool(store, background_jobs=manager)

    async def _run():
        result = await tool.invoke(
            {
                "entrypoint": "stage2_run",
                "args": ["--period", "2026-06", "--data-root", str(root), "--trigger", "审核已通过，执行阶段二", "--run-id", "bg-stage2"],
            },
            ctx,
        )
        assert result.is_error is False
        assert result.meta["background_job"] is True
        job = await manager.wait(result.meta["job_id"], timeout_s=30)
        assert job is not None
        return job

    job = asyncio.run(_run())

    assert job.status == "succeeded"
    assert (root / "审核" / "stage2_202606.json").is_file()
    assert "stage2_succeeded" in job.stdout_tail


def test_regression_check_covers_manifest_wrapper_and_fail_closed(tmp_path):
    skill = _copy_wrapper_skill(tmp_path)
    root = tmp_path
    _write(
        skill / "SKILL.md",
        "\n".join([
            "project: baixingle",
            "package: arkclaw-baixingle",
            "agent:baixingle:hr-payroll:stage2-run",
            "baixingle.hr_payroll",
            "stage2_run",
            "run_yejijisuan_stage2.py",
            "background: true",
            "customer_demo_default: false",
            "requires_human_review: true",
            "requires_explicit_stage2_trigger: true",
            "depends_on_skill: jichuxinxi",
            "不得自动触发本 skill",
            "缺少审核通过状态",
        ]),
    )
    for rel in [
        "confirm.py",
        "xiaoshoushuju/scripts/run_pipeline.py",
        "jichushuju/scripts/run_pipeline.py",
        "jixiaoticheng/scripts/run_salary.py",
        "caiwubiao/scripts/run_caiwubiao.py",
        "文档/执行流程提示词.md",
    ]:
        _write(skill / rel)

    regression = _load_regression_module()
    results = regression.check_yejijisuan(root)

    assert all(item.status == "pass" for item in results)
    assert {item.check for item in results} == {"inputs", "manifest", "wrapper", "fail_closed"}


def test_visible_skills_keep_yejijisuan_internal_only(tmp_path):
    _write(
        tmp_path / "skills" / "custom" / "yejijisuan" / "SKILL.md",
        "\n".join([
            "---",
            "name: yejijisuan",
            "description: controlled stage2",
            "project: baixingle",
            "package: arkclaw-baixingle",
            "allowed-tools: [run_skill_script]",
            "permission_codes: [agent:baixingle:hr-payroll:stage2-run]",
            "---",
            "body",
        ]),
    )
    store = SkillStore([str(tmp_path / "skills")]).discover()
    ordinary = RunContext(
        run_id="r1",
        thread_id="t1",
        project="baixingle",
        identity=Identity(user_id="u", permissions=["agent:baixingle:skill:run"]),
    )
    ordinary.state["allowed_tools"] = ["run_skill_script"]
    internal = ordinary.model_copy(
        update={"identity": Identity(user_id="u", permissions=["agent:baixingle:hr-payroll:stage2-run"])},
        deep=True,
    )

    assert "yejijisuan" not in {skill.name for skill in visible_skills(ordinary, store)}
    assert "yejijisuan" in {skill.name for skill in visible_skills(internal, store)}
