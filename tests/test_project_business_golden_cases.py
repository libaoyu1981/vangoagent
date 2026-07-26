from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

from openpyxl import load_workbook

from app.projects.biao.notice_stats_tool import NoticeStatsTool
from app.projects.yanchang.yanchang_tools import PlanStatsTool, WeighStatsTool
from vango_harness.context import Identity, RunContext
from vango_harness.skills.parser import parse_skill_md
from vango_harness.tools.builtins.skill_script import RunSkillScriptTool


REPO_ROOT = Path(__file__).resolve().parents[1]

BAIXINGLE_SKILL_ENTRYPOINTS = {
    "kh-expiry-assessment": {"report"},
    "price-increase-analysis": {"analyze"},
    "mt-platform-report": {"compute"},
    "zl-warning-task": {"confirm"},
    "yb-medical-policy": {"run", "refresh"},
    "near-expiry-policy": {"run", "refresh"},
    "ps-delivery-report": {"run", "fetch_sources"},
}


class _FakeDB:
    def __init__(self, rows):
        self.rows = rows
        self.sql = ""
        self.params = []

    def query(self, sql, params):
        self.sql = sql
        self.params = list(params)
        return self.rows


class _OneSkillStore:
    def __init__(self, skill):
        self.skill = skill

    def names(self):
        return [self.skill.name]

    def get(self, name):
        if name != self.skill.name:
            raise KeyError(name)
        return self.skill

    def list(self):
        return [self.skill]

    def package_enabled(self, package_id):
        return True


def _ctx(project: str, *, permissions: list[str] | None = None, attrs: dict | None = None) -> RunContext:
    return RunContext(
        run_id="golden-run",
        thread_id="golden-thread",
        project=project,
        identity=Identity(
            user_id="golden-user",
            permissions=permissions or ["*"],
            attrs=attrs or {"data_scope": "ALL"},
        ),
        state={"agent_profile": project, "allowed_tools": ["run_skill_script"]},
    )


def _load_script_module(module_name: str, path: Path):
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _sheet_sample(ws, *, rows: int = 20):
    sample = []
    max_cols = 0
    for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
        values = list(row)
        max_cols = max(max_cols, len(values))
        sample.append(values)
        if idx >= rows:
            break
    return sample, max_cols


def _text_cells(rows) -> list[str]:
    return [str(value) for row in rows for value in row if value is not None]


def _assert_workbook_sheet(
    path: Path,
    sheet: str,
    *,
    min_rows: int,
    min_cols: int,
    required_cells: set[str],
    scan_rows: int = 20,
) -> None:
    assert path.is_file(), f"missing workbook: {path}"
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        assert sheet in workbook.sheetnames
        ws = workbook[sheet]
        rows, sampled_cols = _sheet_sample(ws, rows=max(scan_rows, min_rows if min_rows <= 1000 else scan_rows))
        actual_rows = ws.max_row or len(rows)
        actual_cols = ws.max_column or sampled_cols
        assert actual_rows >= min_rows
        assert actual_cols >= min_cols
        cells = _text_cells(rows)
        missing = {required for required in required_cells if not any(required in cell for cell in cells)}
        assert not missing, f"{path}:{sheet} missing cells {sorted(missing)}"
    finally:
        workbook.close()


def _assert_workbook_sheets(path: Path, expected: list[str]) -> None:
    assert path.is_file(), f"missing workbook: {path}"
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        assert workbook.sheetnames == expected
    finally:
        workbook.close()


def _load_json(path: Path):
    assert path.is_file(), f"missing json: {path}"
    return json.loads(path.read_text(encoding="utf-8"))


def _latest(path: Path, pattern: str) -> Path:
    matches = sorted(path.glob(pattern))
    assert matches, f"missing files under {path} matching {pattern}"
    return matches[-1]


def _assert_snapshot_file(base: Path, rel: str, *, expected_bytes: int | None = None, min_bytes: int = 1) -> None:
    path = base / rel
    assert path.is_file(), f"snapshot file missing: {path}"
    size = path.stat().st_size
    assert size >= min_bytes
    if expected_bytes is not None:
        assert size == expected_bytes


def test_yanchang_plan_stats_golden_compiles_latest_active_plan_query():
    db = _FakeDB([("huaye", 20000.0), ("xiaoyi", 6000.0)])
    result = asyncio.run(
        PlanStatsTool(db).invoke(
            {
                "metric": "qty_sum",
                "group_by": ["dest"],
                "date_from": "2026-06-01",
                "date_to": "2026-06-30",
                "order": "count_desc",
                "limit": 2,
            },
            _ctx("yanchang"),
        )
    )

    assert result.is_error is not True
    assert result.meta["rows"] == [("huaye", 20000.0), ("xiaoyi", 6000.0)]
    assert "from transport_plan" in result.meta["sql"]
    assert "project = %s" in result.meta["sql"]
    assert "is_latest = true" in result.meta["sql"]
    assert "status = 'ACTIVE'" in result.meta["sql"]
    assert "plan_date >= %s" in result.meta["sql"]
    assert "plan_date <= %s" in result.meta["sql"]
    assert result.meta["params"] == ["yanchang", "2026-06-01", "2026-06-30"]


def test_yanchang_weigh_stats_golden_compiles_readonly_weighbill_query():
    db = _FakeDB([("mixed-coal", 1234.5), ("fine-coal", 888.0)])
    result = asyncio.run(
        WeighStatsTool(db).invoke(
            {
                "metric": "net_sum",
                "group_by": ["material"],
                "carrier": "team-a",
                "date_from": "2026-06-01",
                "date_to": "2026-06-30",
                "order": "count_desc",
                "limit": 2,
            },
            _ctx("yanchang"),
        )
    )

    assert result.is_error is not True
    assert result.meta["rows"] == [("mixed-coal", 1234.5), ("fine-coal", 888.0)]
    assert "from weighbill" in result.meta["sql"]
    assert "project = %s" in result.meta["sql"]
    assert "carrier ilike %s escape '\\'" in result.meta["sql"]
    assert "gross_time::date >= %s" in result.meta["sql"]
    assert "gross_time::date <= %s" in result.meta["sql"]
    assert result.meta["params"] == ["yanchang", "%team-a%", "2026-06-01", "2026-06-30"]


def test_biao_notice_stats_golden_enforces_rls_and_compiles_keyword_trend_query():
    db = _FakeDB([("2026-06", 12), ("2026-05", 8)])
    result = asyncio.run(
        NoticeStatsTool(db).invoke(
            {
                "group_by": ["month"],
                "keyword": "energy",
                "date_from": "2026-05-01",
                "date_to": "2026-06-30",
                "order": "key",
                "limit": 2,
            },
            _ctx("biao", attrs={"data_scope": "DEPT", "region_scope": "Shaanxi"}),
        )
    )

    assert result.is_error is not True
    assert result.meta["rows"] == [("2026-06", 12), ("2026-05", 8)]
    assert "from notices" in result.meta["sql"]
    assert "region_name ilike %s escape '\\'" in result.meta["sql"]
    assert "title ilike %s escape '\\'" in result.meta["sql"]
    assert "publish_date::date >= %s" in result.meta["sql"]
    assert "publish_date::date <= %s" in result.meta["sql"]
    assert result.meta["params"] == ["%Shaanxi%", "%energy%", "2026-05-01", "2026-06-30"]


def test_jianyan_analysis_golden_exposes_business_script_entrypoints():
    skill_dir = REPO_ROOT / "skills" / "jianyan-analysis"
    skill = parse_skill_md((skill_dir / "SKILL.md").read_text(encoding="utf-8"), path=str(skill_dir), root=str(REPO_ROOT))
    ctx = _ctx("jianyan", permissions=["agent:jianyan:analysis:run", "agent:jianyan:skill:run"])
    ctx.state["active_skill"] = "jianyan-analysis"
    schema = RunSkillScriptTool(_OneSkillStore(skill)).schema_for(
        ctx
    )

    assert schema is not None
    entrypoints = set(schema["function"]["parameters"]["properties"]["entrypoint"]["enum"])
    expected = {
        "init",
        "quality",
        "dashboard",
        "margin",
        "price_authority",
        "price_audit",
        "governance",
        "reconcile_his",
    }
    assert expected <= entrypoints


def test_baixingle_seven_skill_manifests_lock_project_package_permission_and_entrypoints():
    for skill_name, expected_entrypoints in BAIXINGLE_SKILL_ENTRYPOINTS.items():
        skill_dir = REPO_ROOT / "skills" / "custom" / skill_name
        skill = parse_skill_md((skill_dir / "SKILL.md").read_text(encoding="utf-8"), path=str(skill_dir), root=str(REPO_ROOT))
        vango = (skill.metadata or {}).get("vango") or {}
        runtime = vango.get("runtime") or {}
        entrypoints = runtime.get("entrypoints") or {}

        assert skill.name == skill_name
        assert skill.project == "baixingle"
        assert skill.package == "arkclaw-baixingle"
        assert "agent:baixingle:skill:run" in skill.permission_codes
        assert expected_entrypoints <= set(entrypoints)
        assert vango.get("project") == "baixingle"
        assert vango.get("package") == "arkclaw-baixingle"
        assert "password" not in json.dumps(vango, ensure_ascii=False).lower()


def test_baixingle_routing_golden_cases_keep_active_skill_and_live_entrypoints_stable():
    routing = _load_script_module("baixingle_routing_eval_for_business_golden", REPO_ROOT / "scripts" / "baixingle_routing_eval.py")

    cases_path = REPO_ROOT / "evals" / "skills" / "baixingle_routing.jsonl"
    results = routing.collect_results(cases_path, root=REPO_ROOT)
    failures = [item for item in results if item.status == "fail"]
    assert not failures, "\n".join(f"{item.case_id}: {item.message}" for item in failures)

    cases = routing.load_cases(cases_path)
    assert {case.expected_skill for case in cases} == set(BAIXINGLE_SKILL_ENTRYPOINTS)
    ordinary_cases = [case for case in cases if not case.allow_live_refresh]
    assert ordinary_cases
    assert all(case.expected_entrypoint not in routing.LIVE_ENTRYPOINTS for case in ordinary_cases)


def test_baixingle_business_golden_artifacts_match_current_demo_snapshot():
    base = REPO_ROOT / "skills" / "custom"

    kh = base / "kh-expiry-assessment"
    kh_assessment = kh / "导出结果" / "2026年6月门店近效期预警考核核对.xlsx"
    _assert_workbook_sheets(kh_assessment, ["6月近效期预警考核核对", "门店档次", "战区档次", "6月份完成", "6月份任务"])
    _assert_workbook_sheet(
        kh_assessment,
        "6月近效期预警考核核对",
        min_rows=200,
        min_cols=30,
        required_cells={"门店编号", "门店名称", "近效期预警", "红色预警", "橙色预警", "黄色预警"},
    )
    _assert_workbook_sheet(
        kh / "导出结果" / "近效期明细查询_2026年6月.xlsx",
        "近效期明细",
        min_rows=20,
        min_cols=12,
        required_cells={"开单日期", "商品通用名称", "效期状态", "距效期天数"},
    )
    _assert_workbook_sheet(
        kh / "导出结果" / "门店天天销售汇总分析_2026年5月.xlsx",
        "门店天天销售汇总",
        min_rows=20,
        min_cols=40,
        required_cells={"门店编号", "门店名称", "价税合计", "实收金额"},
    )

    price_report = _latest(base / "price-increase-analysis" / "涨价分析结果", "涨价分析_*.xlsx")
    _assert_workbook_sheets(price_report, ["涨价分析"])
    _assert_workbook_sheet(
        price_report,
        "涨价分析",
        min_rows=50,
        min_cols=35,
        required_cells={"货号", "通用名", "末次进价", "现进价", "涨浮", "商品部意见", "物价科意见"},
    )

    mt = base / "mt-platform-report"
    mt_report = mt / "导出结果" / "2026第三方平台报表.xlsx"
    _assert_workbook_sheets(mt_report, ["月计划", "月", "季度", "年"])
    _assert_workbook_sheet(mt_report, "月计划", min_rows=12, min_cols=5, required_cells={"月计划", "销售额", "毛利额", "订单数", "客单价"})
    _assert_workbook_sheet(mt_report, "月", min_rows=100, min_cols=12, required_cells={"销售金额", "毛利额", "订单数", "经营品种数"})
    erp_cost = _load_json(mt / ".work" / "data" / "erp_cost.json")
    zhongtai_orders = _load_json(mt / ".work" / "data" / "zhongtai_orders.json")
    assert len(erp_cost) == 62452
    assert {"HH", "TM", "JJ", "SPMC", "LSJ"} <= set(erp_cost[0])
    assert len(zhongtai_orders) == 46
    assert {"订单号", "门店编号", "订单总金额", "订单状态"} <= set(zhongtai_orders[0])

    zl_report = base / "zl-warning-task" / "导出结果" / "预警任务确定7.1.xlsx"
    _assert_workbook_sheets(zl_report, ["底表", "确定版", "任务数据"])
    _assert_workbook_sheet(zl_report, "确定版", min_rows=200, min_cols=9, required_cells={"门店编号", "门店名称", "7月近效期预警任务", "7月红色预警任务"})

    yb = base / "yb-medical-policy"
    yb_out = yb / "导出结果"
    yb_manifest_path = _latest(yb_out, "yb_source_batch_20260601-20260630_*.json")
    yb_manifest = _load_json(yb_manifest_path)
    assert yb_manifest["skill"] == "yb-medical-policy"
    assert yb_manifest["range"] == "20260601-20260630"
    assert yb_manifest["state"] == "complete"
    assert "password" not in json.dumps(yb_manifest, ensure_ascii=False).lower()
    yb_files = {item["query"]: item for item in yb_manifest["files"]}
    assert set(yb_files) == {"stock_sales_cost", "store_inbound"}
    for item in yb_files.values():
        _assert_snapshot_file(yb, item["path"], expected_bytes=item["bytes"])
    yb_xlsx = sorted(path for path in yb_out.rglob("*.xlsx") if path.parent.name == "6月")
    yb_pdf = sorted(path for path in yb_out.rglob("*.pdf") if path.parent.name == "6月")
    assert len(yb_xlsx) == 10
    assert len(yb_pdf) == 8
    attachment1 = next(path for path in yb_xlsx if path.name.startswith("附件1"))
    attachment2 = next(path for path in yb_xlsx if path.name.startswith("附件2"))
    _assert_workbook_sheet(attachment1, "附件1", min_rows=100, min_cols=9, required_cells={"附件1", "常用医保药品价格监测信息表"})
    _assert_workbook_sheet(attachment2, "附件2", min_rows=100, min_cols=15, required_cells={"附件2", "2026 年 6 月医保药品采销信息表"})

    near = base / "near-expiry-policy"
    near_out = near / "导出结果"
    near_manifest = _load_json(_latest(near_out, "near_expiry_source_batch_202606_*.json"))
    assert near_manifest["skill"] == "near-expiry-policy"
    assert near_manifest["period"] == "2026-06"
    assert near_manifest["state"] == "complete"
    assert "password" not in json.dumps(near_manifest, ensure_ascii=False).lower()
    assert [item["query"] for item in near_manifest["files"]] == ["expiry_detail"]
    for item in near_manifest["files"]:
        _assert_snapshot_file(near, item["path"], expected_bytes=item["bytes"])
    near_report = _latest(near_out, "6月预警及近效期政策设置*.xlsx")
    _assert_workbook_sheet(
        near_report,
        "Sheet",
        min_rows=100000,
        min_cols=25,
        required_cells={"军团", "战区", "门店编号", "商品通用名称", "预警政策", "毛利率"},
    )

    ps = base / "ps-delivery-report"
    ps_aggregates = _load_json(ps / ".work" / "tmp" / "aggregates.json")
    assert ps_aggregates["reportLabel"] == "2026年6月"
    assert ps_aggregates["stopFlagExclude"] is True
    assert ps_aggregates["periods"]["current"] == {"start": "2026-06-01", "end": "2026-06-30"}
    assert ps_aggregates["periods"]["prev"] == {"start": "2026-05-01", "end": "2026-05-31"}
    assert ps_aggregates["periods"]["yoy"] == {"start": "2025-06-01", "end": "2025-06-30"}
    assert len(ps_aggregates["sales"]["current"]) >= 6
    assert len(ps_aggregates["order"]["current"]) >= 6
    order_current = ps_aggregates["order"]["current"]
    order_count = sum(sum(status_counts.values()) for status_counts in order_current.values())
    delivered_count = sum(status_counts.get("完全调拨", 0) + status_counts.get("部分调拨", 0) for status_counts in order_current.values())
    assert order_count == 254667
    assert delivered_count == 225263
    assert round(delivered_count / order_count, 4) == 0.8845
    ps_report = ps / "配送导出结果" / "配送部样表.xlsx"
    _assert_workbook_sheets(ps_report, ["6月", "Sheet3"])
    _assert_workbook_sheet(ps_report, "6月", min_rows=150, min_cols=13, required_cells={"配送部2026年6月报表", "品毛贡", "合计", "配送率"})


def test_four_project_business_golden_cases_are_bound_to_package_permission_and_trace_gate():
    regression = _load_script_module("project_skill_regression_for_business_golden", REPO_ROOT / "scripts" / "project_skill_regression.py")

    results = regression.collect_results(REPO_ROOT)
    failures = [item for item in results if item.status == "fail"]
    assert not failures, "\n".join(f"{item.project}::{item.check}: {item.message}" for item in failures)

    required_project_checks = {
        "extension_package",
        "package_default_skill",
        "package_script_tool",
        "package_agent_profile",
        "package_skill_run_permission",
        "permission_catalog",
        "frontend_skill_upload_context",
    }
    for project, expected_package in regression.EXPECTED_PACKAGE_IDS.items():
        passed = {item.check for item in results if item.project == project and item.status == "pass"}
        assert required_project_checks <= passed
        package_result = next(item for item in results if item.project == project and item.check == "extension_package")
        assert package_result.metrics["package_id"] == expected_package

    platform_passes = {item.check for item in results if item.project == "_platform" and item.status == "pass"}
    assert {"used_skill_ui", "trace_ui"} <= platform_passes
