from __future__ import annotations

import importlib.util
import sys
import zipfile
from pathlib import Path


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "baixingle_p0_regression.py"
spec = importlib.util.spec_from_file_location("baixingle_p0_regression", SCRIPT_PATH)
regression = importlib.util.module_from_spec(spec)
assert spec and spec.loader
sys.modules[spec.name] = regression
spec.loader.exec_module(regression)


def _touch(path: Path, content: bytes = b"x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def _xlsx(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/worksheets/sheet1.xml", "<worksheet/>")
        zf.writestr("xl/sharedStrings.xml", "x" * 2048)


def _kh_root(tmp_path: Path) -> Path:
    base = tmp_path / "skills" / "custom" / "kh-expiry-assessment"
    _touch(base / "SKILL.md")
    _touch(base / ".work" / "kh_expiry_assessment.py")
    _touch(base / "khAgent_ERP导出sql" / "报表禁用.txt")
    _touch(base / "khAgent_ERP导出sql" / "近效期明细查询.txt")
    _touch(base / "参考文件" / "档次.xls")
    _xlsx(base / "参考文件" / "店长信息.xlsx")
    _xlsx(base / "参考文件" / "区域经理信息.xlsx")
    _xlsx(base / "参考文件" / "5月各项任务下发.xlsx")
    _xlsx(base / "导出结果" / "2026年5月门店近效期预警考核核对.xlsx")
    _xlsx(base / "导出结果" / "近效期明细查询_2026年5月.xlsx")
    _xlsx(base / "导出结果" / "门店天天销售汇总分析_2026年4月.xlsx")
    return tmp_path


def test_kh_regression_passes_when_monthly_task_workbook_exists(tmp_path):
    root = _kh_root(tmp_path)

    results = regression.check_kh(root, (2026, 5), expect_outputs=True)

    assert all(item.status == "pass" for item in results)
    assert {item.check for item in results} == {"inputs", "monthly_task_workbook", "outputs"}


def test_kh_regression_fails_fast_for_missing_monthly_task_workbook(tmp_path):
    root = _kh_root(tmp_path)

    results = regression.check_kh(root, (2026, 6), expect_outputs=False)

    task = next(item for item in results if item.check == "monthly_task_workbook")
    assert task.status == "fail"
    assert "missing 6月 task workbook" in task.message


def _zl_root(tmp_path: Path) -> Path:
    base = tmp_path / "skills" / "custom" / "zl-warning-task"
    _touch(
        base / "SKILL.md",
        "\n".join([
            "---",
            "schema_version: 2",
            "name: zl-warning-task",
            "project: baixingle",
            "package: arkclaw-baixingle",
            "permission_codes: [agent:baixingle:skill:run]",
            "metadata:",
            "  vango:",
            "    runtime:",
            "      entrypoints:",
            "        confirm:",
            "          path: .work/confirm_warning_task.py",
            "---",
            "body",
        ]).encode("utf-8"),
    )
    _touch(base / ".work" / "confirm_warning_task.py")
    _touch(base / ".work" / "warning_task_export.py")
    _touch(base / ".work" / "dbcfg.json", b'{"password":"enc:test"}')
    _touch(base / ".work" / "assets" / "erp_export_sql" / "store_inventory.txt")
    _touch(base / ".work" / "assets" / "erp_export_sql" / "sales_detail.txt")
    _touch(base / ".work" / "assets" / "erp_export_sql" / "hq_inventory.txt")
    _xlsx(base / "参考数据" / "6月各项任务下发.xlsx")
    _xlsx(base / "导出结果" / "预警任务确定7.1.xlsx")
    return tmp_path


def test_zl_regression_is_part_of_formal_skill_checks(tmp_path):
    root = _zl_root(tmp_path)

    results = regression.check_zl(root, (2026, 7), expect_outputs=True)

    assert all(item.status == "pass" for item in results)
    assert {item.check for item in results} == {"manifest", "inputs", "monthly_task_workbook", "outputs"}


def _yb_root(tmp_path: Path) -> Path:
    base = tmp_path / "skills" / "custom" / "yb-medical-policy"
    _touch(
        base / "SKILL.md",
        "\n".join([
            "---",
            "schema_version: 2",
            "name: yb-medical-policy",
            "description: Medical policy reports",
            "version: 1.0.0",
            "project: baixingle",
            "package: arkclaw-baixingle",
            "permission_codes: [agent:baixingle:skill:run]",
            "security:",
            "  network_access: allowlist",
            "  network_allowlist:",
            "    - oracle://124.70.96.106:1521/server",
            "metadata:",
            "  vango:",
            "    runtime:",
            "      entrypoints:",
            "        run:",
            "          path: .work/run_medical_policy.js",
            "---",
            "body",
        ]).encode("utf-8"),
    )
    for rel in [
        ".work/run_medical_policy.js",
        ".work/fetch_sources.js",
        ".work/build_medical_reports.js",
        ".work/lib.js",
        ".work/dbcfg.json",
        ".work/package.json",
        "ERP导出sql/门店入口明细.txt",
        "ERP导出sql/总部库存门店销售查询（进价）.txt",
    ]:
        _touch(base / rel, b"x" * 2048)
    _xlsx(base / "医保基础数据" / "附件1 陕西咸阳百姓乐大药房连锁有限公司常用医保药品价格监测信息表-样表.xlsx")
    _xlsx(base / "医保基础数据" / "附件2 渭南百姓乐大药房连锁有限公司医保药品采销信息表确定版-样表.xlsx")
    _touch(base / "医保基础数据" / "渭南战区医保门店目录.xls", b"x" * 2048)
    for name in ["ybgz.png", "第二分公司.png", "第三分公司.png", "第四分公司.png"]:
        _touch(base / "医保基础数据" / name, b"x" * 2048)
    _touch(base / "导出结果" / "门店入口明细_20260601-20260630_20260708-120000.csv", b"x" * 2048)
    _touch(base / "导出结果" / "总部库存门店销售查询（进价）_20260601-20260630_20260708-120000.csv", b"x" * 2048)
    report_dirs = [
        ("华州区", "华州区"),
        ("华阴区", "010213001_华阴第一分公司"),
        ("临渭区", "010211002_临渭区第二分公司"),
        ("临渭区", "010211008_临渭区第三分公司"),
        ("临渭区", "010211009_临渭区第四分公司"),
    ]
    pdf_count = 0
    for district, label in report_dirs:
        for attachment in ["附件1", "附件2"]:
            _xlsx(base / "导出结果" / district / "6月" / f"{attachment}_{label}_6月医保报表.xlsx")
            if district != "华阴区":
                _touch(base / "导出结果" / district / "6月" / f"{attachment}_{label}_6月医保报表.pdf", b"x" * 2048)
                pdf_count += 1
    assert pdf_count == 8
    return tmp_path


def test_yb_medical_policy_regression_checks_inputs_and_outputs(tmp_path):
    root = _yb_root(tmp_path)

    results = regression.check_yb(root, (2026, 6), expect_outputs=True)

    assert all(item.status == "pass" for item in results)
    assert {item.check for item in results} == {
        "manifest",
        "business_inputs",
        "monthly_source_exports",
        "report_outputs",
        "pdf_outputs",
    }


def _near_expiry_root(tmp_path: Path) -> Path:
    base = tmp_path / "skills" / "custom" / "near-expiry-policy"
    _touch(
        base / "SKILL.md",
        "\n".join([
            "---",
            "name: near-expiry-policy",
            "description: Near expiry policy report",
            "version: 1.0.0",
            "project: baixingle",
            "package: arkclaw-baixingle",
            "permission_codes: [agent:baixingle:skill:run]",
            "security:",
            "  network_access: allowlist",
            "  network_allowlist:",
            "    - oracle://124.70.96.106:1521/server",
            "metadata:",
            "  vango:",
            "    runtime:",
            "      entrypoints:",
            "        run:",
            "          path: .work/run_near_expiry_policy.js",
            "---",
            "body",
        ]).encode("utf-8"),
    )
    _touch(
        base / ".work" / "run_near_expiry_policy.js",
        "\n".join([
            "const marker = '_staging near_expiry_source_batch_ VANGO_SKILL_RESULT_JSON run_near_expiry_policy.js output target:';",
            "console.log(marker);",
        ]).encode("utf-8"),
    )
    for rel in [
        ".work/fetch_sources.js",
        ".work/build_policy_report.js",
        ".work/lib.js",
        ".work/dbcfg.json",
        ".work/package.json",
        "基础数据/门店近效期商品明细.txt",
        "基础数据/储备品种库存查询.txt",
    ]:
        _touch(base / rel, b"x" * 2048)
    _xlsx(base / "导出结果" / "门店近效期商品明细_20260708.xlsx")
    _xlsx(base / "导出结果" / "6月预警及近效期政策设置（6.1-6.30号）.xlsx")
    return tmp_path


def test_near_expiry_policy_regression_checks_inputs_and_outputs(tmp_path):
    root = _near_expiry_root(tmp_path)

    results = regression.check_near_expiry(root, (2026, 6), expect_outputs=True)

    assert all(item.status == "pass" for item in results)
    assert {item.check for item in results} == {
        "manifest",
        "wrapper",
        "source_export",
        "report_output",
    }


def _ps_delivery_root(tmp_path: Path) -> Path:
    base = tmp_path / "skills" / "custom" / "ps-delivery-report"
    _touch(
        base / "SKILL.md",
        "\n".join([
            "---",
            "name: ps-delivery-report",
            "description: Delivery report",
            "version: 1.0.0",
            "project: baixingle",
            "package: arkclaw-baixingle",
            "permission_codes: [agent:baixingle:skill:run]",
            "security:",
            "  network_access: allowlist",
            "  network_allowlist:",
            "    - oracle://124.70.96.106:1521/server",
            "metadata:",
            "  vango:",
            "    runtime:",
            "      entrypoints:",
            "        run:",
            "          path: .work/run_delivery_report.js",
            "---",
            "body",
        ]).encode("utf-8"),
    )
    _touch(
        base / ".work" / "run_delivery_report.js",
        "\n".join([
            "const marker = 'fetch_aggregates.js build_report.js backupFile restoreBackup VANGO_SKILL_RESULT_JSON 配送部样表.xlsx';",
            "console.log(marker);",
        ]).encode("utf-8"),
    )
    for rel in [
        ".work/fetch_aggregates.js",
        ".work/build_report.js",
        ".work/fetch_sources.js",
        ".work/export_verify.js",
        ".work/lib.js",
        ".work/dbcfg.json",
        ".work/package.json",
        "配送ERP导出sql/门店订货计划明细.txt",
        "配送ERP导出sql/销售出库明细.txt",
    ]:
        _touch(base / rel, b"x" * 2048)
    _xlsx(base / ".work" / "templates" / "配送部样表.template.xlsx")
    aggregate = {
        "reportLabel": "2026年6月",
        "sales": {"current": {"品牌提升": {"amt": 1, "cnt": 1}}},
        "order": {"current": {"品牌提升": {"完全调拨": 1}}},
    }
    aggregate_path = base / ".work" / "tmp" / "aggregates.json"
    aggregate_path.parent.mkdir(parents=True, exist_ok=True)
    aggregate_path.write_text(regression.json.dumps(aggregate, ensure_ascii=False), encoding="utf-8")
    _xlsx(base / "配送导出结果" / "配送部样表.xlsx")
    return tmp_path


def test_ps_delivery_report_regression_checks_inputs_and_outputs(tmp_path):
    root = _ps_delivery_root(tmp_path)

    results = regression.check_ps_delivery(root, (2026, 6), expect_outputs=True)

    assert all(item.status == "pass" for item in results)
    assert {item.check for item in results} == {
        "manifest",
        "wrapper",
        "aggregates",
        "report_output",
    }
