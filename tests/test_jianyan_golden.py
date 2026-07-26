"""jianyan 项目 golden 数字断言：连本地真实库校验关键不变量，并冒烟实跑分析脚本。

依赖本机 PostgreSQL 真实数据（约 195 万行检验明细）。运行前需设置环境变量
``JIANYAN_DSN``（如 postgresql://postgres:***@127.0.0.1:5432/jianyan）；
未设置或库不可达时整组测试自动 skip，不影响 CI。
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from app.projects.jianyan.project import resolve_dsn
import pytest

from vango_harness.context import Identity, RunContext
from vango_harness.skills.installer import export_skill_to_archive
from vango_harness.skills.store import SkillStore
from vango_harness.tools.builtins.skill_script import RunSkillScriptTool

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "jianyan-analysis" / "scripts"

# 脚本全量扫描 195 万行明细，预留充足超时（本机实测最长约 70 秒）
SCRIPT_TIMEOUT_S = 600

# 关键不变量：本地真实库各表行数（数据集固定，不随分析脚本改动变化）
TABLE_GOLDEN_COUNTS = {
    "jianyan_detail": 1_952_771,
    "jianyan_item_master": 1_978,
    "jianyan_price_authority": 1_345,
    "jianyan_his_charge": 1_110,
}

JIANYAN_SKILL_NAMES = (
    "jianyan-analysis",
    "jianyan-analyst",
    "jianyan-quality",
    "jianyan-price",
    "jianyan-reconcile",
)

SPECIALIST_SHARED_SCRIPTS = {
    "jianyan-analyst": ("_jianyan_runtime.py", "init_database.py", "dashboard.py", "margin.py"),
    "jianyan-quality": (
        "_jianyan_runtime.py",
        "init_database.py",
        "quality_report.py",
        "master_data_governance.py",
    ),
    "jianyan-price": (
        "_jianyan_runtime.py",
        "init_database.py",
        "price_audit.py",
        "price_vs_authority.py",
    ),
    "jianyan-reconcile": ("_jianyan_runtime.py", "init_database.py", "reconcile_his.py"),
}

SPECIALIST_ARKCLAW_ENTRYPOINTS = {
    "jianyan-analyst": {
        "init": "init_database.py",
        "dashboard": "dashboard.py",
        "margin": "margin.py",
    },
    "jianyan-quality": {
        "init": "init_database.py",
        "quality": "quality_report.py",
        "governance": "master_data_governance.py",
    },
    "jianyan-price": {
        "init": "init_database.py",
        "price_audit": "price_audit.py",
        "price_authority": "price_vs_authority.py",
    },
    "jianyan-reconcile": {
        "init": "init_database.py",
        "reconcile_his": "reconcile_his.py",
    },
}

SPECIALIST_NATURAL_DEFAULTS = {
    "jianyan-analyst": ("dashboard", "整体经营怎么样"),
    "jianyan-quality": ("quality", "帮我看看这批检验数据整体质量怎么样"),
    "jianyan-price": ("price_authority", "价格有没有异常"),
    "jianyan-reconcile": ("reconcile_his", "和 HIS 对得上吗"),
}

FULL_VOLUME_ENTRYPOINT_SCRIPTS = (
    "price_audit.py",
    "price_vs_authority.py",
    "master_data_governance.py",
    "reconcile_his.py",
)

ARCHIVE_FORBIDDEN_PARTS = {"__pycache__", "out", ".git", ".jianyan_dsn"}
ARCHIVE_FORBIDDEN_SUFFIXES = {".pyc", ".pyo"}


def test_jianyan_resolve_dsn_prefers_explicit_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    explicit = "postgresql://explicit.invalid:5432/jianyan_isolated"
    monkeypatch.setenv("JIANYAN_DSN", explicit)
    cfg = {
        "jianyan": {"pg_dsn": "postgresql://configured.invalid/jianyan"},
        "biao": {"pg_dsn": "postgresql://derived.invalid/biao"},
    }
    assert resolve_dsn(cfg) == explicit


@pytest.mark.parametrize("skill_name", JIANYAN_SKILL_NAMES)
def test_jianyan_skill_never_persists_database_dsn(skill_name: str) -> None:
    skill_dir = REPO_ROOT / "skills" / skill_name
    runtime = (skill_dir / "scripts" / "_jianyan_runtime.py").read_text(encoding="utf-8")
    init_script = (skill_dir / "scripts" / "init_database.py").read_text(encoding="utf-8")
    assert ".jianyan_dsn" not in runtime
    assert "save_dsn" not in runtime
    assert "save_dsn" not in init_script
    assert "DEFAULT_LOCAL_DSN" not in runtime
    assert "postgresql://postgres:postgres" not in runtime
    assert "must be injected by the deployment environment" in runtime


def test_skill_export_excludes_legacy_jianyan_dsn(tmp_path: Path) -> None:
    skill_dir = tmp_path / "demo-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: export filter test\n---\n",
        encoding="utf-8",
    )
    (skill_dir / ".jianyan_dsn").write_text(
        "postgresql://user:secret@example.invalid/jianyan\n",
        encoding="utf-8",
    )
    generated = skill_dir / "out" / "run-1" / "客户明细.xlsx"
    generated.parent.mkdir(parents=True)
    generated.write_bytes(b"not-a-real-workbook")
    archive = tmp_path / "demo-skill.zip"
    export_skill_to_archive(str(skill_dir), str(archive))
    with zipfile.ZipFile(archive) as zf:
        assert ".jianyan_dsn" not in zf.namelist()
        assert not any(name.startswith("out/") for name in zf.namelist())


def test_skill_export_can_emit_arkclaw_single_root_layout(tmp_path: Path) -> None:
    skill_dir = tmp_path / "demo-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: ArkClaw export layout test\n---\n",
        encoding="utf-8",
    )
    (skill_dir / ".jianyan_dsn").write_text("secret", encoding="utf-8")
    generated = skill_dir / "out" / "run-1" / "customer.xlsx"
    generated.parent.mkdir(parents=True)
    generated.write_bytes(b"generated")
    archive = tmp_path / "demo-skill-arkclaw.zip"
    export_skill_to_archive(str(skill_dir), str(archive), include_root_dir=True)
    with zipfile.ZipFile(archive) as zf:
        names = zf.namelist()
        assert "demo-skill/SKILL.md" in names
        assert all(name.startswith("demo-skill/") for name in names)
        assert not any(".jianyan_dsn" in name or "/out/" in name for name in names)


@pytest.mark.parametrize(
    "skill_name,script_name",
    [
        (skill_name, script_name)
        for skill_name, script_names in SPECIALIST_SHARED_SCRIPTS.items()
        for script_name in script_names
    ],
)
def test_specialist_script_matches_analysis_source(skill_name: str, script_name: str) -> None:
    aggregate = SCRIPTS_DIR / script_name
    specialist = REPO_ROOT / "skills" / skill_name / "scripts" / script_name
    assert specialist.read_bytes() == aggregate.read_bytes(), (
        f"{skill_name}/{script_name} 已偏离 jianyan-analysis 共享源，请同步后再打包"
    )


@pytest.mark.parametrize("skill_name", SPECIALIST_ARKCLAW_ENTRYPOINTS)
def test_specialist_declares_arkclaw_execution_bridge(skill_name: str) -> None:
    skill_dir = REPO_ROOT / "skills" / skill_name
    skill_md = (skill_dir / "SKILL.md").read_text(encoding="utf-8")

    # 只校验「必须声明合法版本」，不锁定具体版本号：
    # 锁死字面量会让每次技能升版都打挂本测试（历史上就因硬编码 1.03 而在升到 1.04 后全红）。
    assert re.search(r'^\s*version:\s*"\d+\.\d+"\s*$', skill_md, re.MULTILINE), (
        f'{skill_name}/SKILL.md 必须声明 version: "X.YY"'
    )
    assert 'allowed-tools: "run_skill_script task read exec process code_execution"' in skill_md
    assert "## 执行桥（必须真实调用）" in skill_md
    assert "当前 Agent 未挂载脚本执行工具，需要启用 exec 或 code_execution 后再运行。" in skill_md
    assert "不得编造数字，也不得空白结束" in skill_md

    for entrypoint, script_name in SPECIALIST_ARKCLAW_ENTRYPOINTS[skill_name].items():
        assert f"| `{entrypoint}` |" in skill_md
        assert f'python3 "{{baseDir}}/scripts/{script_name}"' in skill_md
        assert (skill_dir / "scripts" / script_name).is_file()


@pytest.mark.parametrize(
    "skill_name,default_entrypoint,natural_prompt",
    [
        (skill_name, default_entrypoint, natural_prompt)
        for skill_name, (default_entrypoint, natural_prompt) in SPECIALIST_NATURAL_DEFAULTS.items()
    ],
)
def test_specialist_natural_business_prompt_uses_persistent_database(
    skill_name: str,
    default_entrypoint: str,
    natural_prompt: str,
) -> None:
    skill_md = (REPO_ROOT / "skills" / skill_name / "SKILL.md").read_text(encoding="utf-8")
    frontmatter = skill_md.split("---", 2)[1]

    assert natural_prompt in frontmatter
    assert f"必须直接调用 {default_entrypoint}" in frontmatter
    assert "默认分析已初始化的内置 jianyan 持久数据库" in frontmatter
    assert "不要求上传文件、不扫描工作目录" in frontmatter
    assert "## 默认路由（普通业务问法直接执行）" in skill_md
    assert "已经初始化的内置 `jianyan` 持久数据库" in skill_md
    assert "不得扫描工作目录" in skill_md
    assert "不得要求用户先上传 Excel" in skill_md
    assert "也不得先调用 `init`" in skill_md
    assert "Agent 不自行遍历目录" in skill_md


def _expected_arkclaw_members(skill_dir: Path, skill_name: str) -> dict[str, Path]:
    """ArkClaw 包应当包含的成员：源目录全部文件，排除产物/缓存/密钥，单顶层目录布局。"""
    expected: dict[str, Path] = {}
    for source in skill_dir.rglob("*"):
        if not source.is_file():
            continue
        relative = source.relative_to(skill_dir)
        if (
            set(relative.parts) & ARCHIVE_FORBIDDEN_PARTS
            or source.suffix.lower() in ARCHIVE_FORBIDDEN_SUFFIXES
        ):
            continue
        expected[f"{skill_name}/{relative.as_posix()}"] = source
    return expected


def _assert_archive_matches_source(archive: Path, skill_dir: Path, skill_name: str, hint: str) -> None:
    expected = _expected_arkclaw_members(skill_dir, skill_name)
    with zipfile.ZipFile(archive) as zf:
        actual = {name for name in zf.namelist() if not name.endswith("/")}
        assert actual == set(expected), f"{archive.name} 与源目录成员不一致（{hint}）"
        for member, source in expected.items():
            assert zf.read(member) == source.read_bytes(), (
                f"{archive.name}:{member} 与源文件内容漂移（{hint}）"
            )


@pytest.mark.parametrize("skill_name", SPECIALIST_ARKCLAW_ENTRYPOINTS)
def test_arkclaw_export_reproduces_skill_source(skill_name: str, tmp_path: Path) -> None:
    """打包功能校验：从源码现打一个 ArkClaw 包，成员与内容必须与源目录逐字节一致。

    这是 CI 上真正该跑的断言——它验证「打包器正确」，而不依赖仓库里那个 zip 产物。
    """
    skill_dir = REPO_ROOT / "skills" / skill_name
    archive = tmp_path / f"{skill_name}.zip"
    export_skill_to_archive(str(skill_dir), str(archive), include_root_dir=True)
    _assert_archive_matches_source(archive, skill_dir, skill_name, "打包器输出与源码不符")


@pytest.mark.parametrize("skill_name", SPECIALIST_ARKCLAW_ENTRYPOINTS)
def test_canonical_arkclaw_archive_is_current_when_present(skill_name: str) -> None:
    """过期检测（可选）：本地若已打好 skills/<name>.zip，它必须与当前源码一致。

    该 zip 是 .gitignore 忽略的构建产物、不入库，干净 checkout / CI 上并不存在——
    因此缺失时 skip 而不是 fail（原实现在此处硬 assert，导致 CI 必红）。
    包过期时重新生成：python scripts/package_jianyan_arkclaw.py
    """
    archive = REPO_ROOT / "skills" / f"{skill_name}.zip"
    if not archive.is_file():
        pytest.skip(
            f"未找到本地 ArkClaw 包 {archive.name}（构建产物不入库）；"
            f"如需过期检测，先运行 python scripts/package_jianyan_arkclaw.py"
        )
    skill_dir = REPO_ROOT / "skills" / skill_name
    _assert_archive_matches_source(
        archive, skill_dir, skill_name, "本地包已过期，请重新运行 scripts/package_jianyan_arkclaw.py"
    )


@pytest.mark.parametrize("script_name", FULL_VOLUME_ENTRYPOINT_SCRIPTS)
def test_full_volume_entrypoints_reject_scope_flags(script_name: str) -> None:
    env = dict(os.environ)
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / script_name), "--month", "2026-04"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        env=env,
    )
    assert proc.returncode == 2
    assert "unrecognized arguments" in proc.stderr
    assert "connection" not in proc.stderr.lower()


def _connect():
    """连接本地 jianyan 库；无 DSN 或连不上时 skip。"""
    psycopg2 = pytest.importorskip("psycopg2")
    dsn = os.environ.get("JIANYAN_DSN")
    if not dsn:
        pytest.skip("JIANYAN_DSN 未设置，跳过本地库 golden 断言")
    try:
        return psycopg2.connect(dsn, connect_timeout=5)
    except Exception as exc:  # noqa: BLE001 - 库不可达一律 skip
        pytest.skip(f"本地 jianyan 库不可达，跳过：{exc}")


@pytest.mark.parametrize("table,expected", sorted(TABLE_GOLDEN_COUNTS.items()))
def test_jianyan_golden_table_row_counts(table: str, expected: int) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"select count(*) from {table}")  # 表名来自本文件白名单，非外部输入
            (actual,) = cur.fetchone()
    finally:
        conn.close()
    assert actual == expected, f"{table} 行数 {actual} != golden {expected}"


def _run_script(script_name: str, *args: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    """以子进程实跑分析脚本（只读查询），返回 CompletedProcess。"""
    if not os.environ.get("JIANYAN_DSN"):
        pytest.skip("JIANYAN_DSN 未设置，跳过脚本冒烟实跑")
    env = dict(os.environ)
    env.update(
        {
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
            # Excel 产物写入 pytest 临时目录，不污染 skill 目录
            "OPENCLAW_OUTPUT_DIR": str(tmp_path),
        }
    )
    return subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / script_name), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=SCRIPT_TIMEOUT_S,
        env=env,
    )


def test_quality_report_smoke_outputs_health_score(tmp_path: Path) -> None:
    proc = _run_script("quality_report.py", tmp_path=tmp_path)
    assert proc.returncode == 0, f"quality_report.py 退出码 {proc.returncode}\nstderr:\n{proc.stderr[-2000:]}"
    assert "数据健康分" in proc.stdout
    for expected in (
        "1,952,771 条检验明细",
        "92 / 100",
        "149,635 条（7.7%）",
        "1,826",
        "66,402",
        "64,017",
        "7,410",
        "12,663",
        "9,027,566",
        "7,480 条",
        "5,183 条",
        "396",
        "8,678",
        "302,954",
        "测试数据：**49** 条",
        "优先核查抽样清单",
    ):
        assert expected in proc.stdout
    assert (tmp_path / "数据质量体检_待核查清单.xlsx").is_file()
    assert "Traceback" not in proc.stderr


def test_dashboard_smoke_outputs_monthly_trend(tmp_path: Path) -> None:
    proc = _run_script("dashboard.py", tmp_path=tmp_path)
    assert proc.returncode == 0, f"dashboard.py 退出码 {proc.returncode}\nstderr:\n{proc.stderr[-2000:]}"
    assert "月度趋势" in proc.stdout
    assert "Traceback" not in proc.stderr


def test_quality_specialist_runs_through_vangoagent_entrypoint(tmp_path: Path) -> None:
    dsn = os.environ.get("JIANYAN_DSN")
    if not dsn:
        pytest.skip("JIANYAN_DSN 未设置，跳过 VangoAgent 真实 entrypoint 回归")
    copied_root = tmp_path / "skills"
    shutil.copytree(REPO_ROOT / "skills" / "jianyan-quality", copied_root / "jianyan-quality")
    store = SkillStore([str(copied_root)]).discover()
    ctx = RunContext(
        run_id="jianyan-quality-golden",
        thread_id="jianyan-quality-golden",
        project="jianyan",
        identity=Identity(user_id="golden", permissions=["agent:jianyan:analysis:run"]),
    )
    ctx.state["active_skill"] = "jianyan-quality"
    ctx.state["allowed_tools"] = ["run_skill_script"]
    result = asyncio.run(
        RunSkillScriptTool(store, env_extra={"JIANYAN_DSN": dsn}).invoke(
            {
                "entrypoint": "quality",
                "args": ["--month", "2026-04", "--customer", "高陵"],
            },
            ctx,
        )
    )
    assert result.is_error is False, result.content
    assert result.meta["entrypoint"] == "quality"
    assert "月份 2026-04 · 客户名称包含「高陵」" in result.content
    assert "数据健康分" in result.content
    assert result.meta.get("artifacts"), result.meta
    assert any(item.get("name") == "数据质量体检_待核查清单.xlsx" for item in result.meta["artifacts"])
