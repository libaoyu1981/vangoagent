from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable


DEFAULT_KH_PERIOD = "2026-05"
DEFAULT_MT_PERIOD = "2026-05"
DEFAULT_ZL_TASK_MONTH = "2026-07"
DEFAULT_YB_PERIOD = "2026-06"
DEFAULT_NEAR_EXPIRY_PERIOD = "2026-06"
DEFAULT_PS_PERIOD = "2026-06"


@dataclass
class CheckResult:
    skill: str
    check: str
    status: str
    message: str
    artifacts: list[str] = field(default_factory=list)
    metrics: dict[str, int | str | bool] = field(default_factory=dict)


def _period(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d{4})-(\d{1,2})", (value or "").strip())
    if not match:
        raise argparse.ArgumentTypeError("period must use YYYY-MM")
    year, month = int(match.group(1)), int(match.group(2))
    if month < 1 or month > 12:
        raise argparse.ArgumentTypeError("period month must be 1..12")
    return year, month


def _previous_month(year: int, month: int) -> tuple[int, int]:
    if month == 1:
        return year - 1, 12
    return year, month - 1


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve())).replace("\\", "/")
    except ValueError:
        return str(path)


def _pass(skill: str, check: str, message: str, *, artifacts: Iterable[Path] = (), root: Path,
          metrics: dict[str, int | str | bool] | None = None) -> CheckResult:
    return CheckResult(skill, check, "pass", message, [_rel(p, root) for p in artifacts], metrics or {})


def _fail(skill: str, check: str, message: str, *, artifacts: Iterable[Path] = (), root: Path,
          metrics: dict[str, int | str | bool] | None = None) -> CheckResult:
    return CheckResult(skill, check, "fail", message, [_rel(p, root) for p in artifacts], metrics or {})


def _warn(skill: str, check: str, message: str, *, artifacts: Iterable[Path] = (), root: Path,
          metrics: dict[str, int | str | bool] | None = None) -> CheckResult:
    return CheckResult(skill, check, "warn", message, [_rel(p, root) for p in artifacts], metrics or {})


def _existing_file(path: Path, *, min_bytes: int = 1) -> bool:
    return path.is_file() and path.stat().st_size >= min_bytes


def _xlsx_ok(path: Path) -> bool:
    if not _existing_file(path, min_bytes=1024):
        return False
    if path.suffix.lower() != ".xlsx":
        return True
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
        return "[Content_Types].xml" in names and any(name.startswith("xl/worksheets/") for name in names)
    except zipfile.BadZipFile:
        return False


def _xlsx_sheet_metrics(path: Path) -> dict[str, int | str | bool]:
    metrics: dict[str, int | str | bool] = {"bytes": path.stat().st_size if path.exists() else 0}
    try:
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            metrics["sheet_count"] = len(wb.sheetnames)
            metrics["sheets"] = ",".join(wb.sheetnames[:8])
            for sheet_name in ("底表", "确定版", "任务数据"):
                if sheet_name in wb.sheetnames:
                    ws = wb[sheet_name]
                    metrics[f"{sheet_name}_rows"] = ws.max_row or 0
                    metrics[f"{sheet_name}_cols"] = ws.max_column or 0
        finally:
            wb.close()
    except Exception:
        metrics["sheet_metrics_available"] = False
    return metrics


def _count_json_rows(path: Path) -> int:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        for key in ("rows", "data", "items"):
            value = data.get(key)
            if isinstance(value, list):
                return len(value)
    return 0


def _find_latest(directory: Path, pattern: str) -> Path | None:
    files = [p for p in directory.glob(pattern) if p.is_file()]
    if not files:
        return None
    return max(files, key=lambda p: p.stat().st_mtime)


def _month_range_key(year: int, month: int) -> str:
    if month == 12:
        end_day = 31
    else:
        import calendar

        end_day = calendar.monthrange(year, month)[1]
    return f"{year}{month:02d}01-{year}{month:02d}{end_day:02d}"


def find_kh_task_workbooks(ref_dir: Path, month: int) -> list[Path]:
    month_text = f"{month}月"
    suffixes = {".xls", ".xlsx", ".xlsm"}
    return sorted(
        p for p in ref_dir.iterdir()
        if p.is_file()
        and p.suffix.lower() in suffixes
        and month_text in p.name
        and "任务" in p.name
    )


def check_kh(root: Path, period: tuple[int, int], *, expect_outputs: bool) -> list[CheckResult]:
    repo = root
    skill = "kh-expiry-assessment"
    base = repo / "skills" / "custom" / skill
    year, month = period
    prev_year, prev_month = _previous_month(year, month)
    results: list[CheckResult] = []

    required = [
        base / "SKILL.md",
        base / ".work" / "kh_expiry_assessment.py",
        base / "khAgent_ERP导出sql" / "报表禁用.txt",
        base / "khAgent_ERP导出sql" / "近效期明细查询.txt",
        base / "参考文件" / "档次.xls",
        base / "参考文件" / "店长信息.xlsx",
        base / "参考文件" / "区域经理信息.xlsx",
    ]
    missing = [p for p in required if not _existing_file(p)]
    if missing:
        results.append(_fail(skill, "inputs", "required kh inputs are missing", artifacts=missing, root=repo))
        return results
    results.append(_pass(skill, "inputs", "static kh inputs are present", artifacts=required, root=repo))

    task_files = find_kh_task_workbooks(base / "参考文件", month)
    if task_files:
        results.append(_pass(
            skill,
            "monthly_task_workbook",
            f"found {month}月 task workbook",
            artifacts=task_files,
            root=repo,
            metrics={"period": f"{year}-{month:02d}", "task_files": len(task_files)},
        ))
    else:
        results.append(_fail(
            skill,
            "monthly_task_workbook",
            f"missing {month}月 task workbook under 参考文件; full assessment will fail unless --task-file is provided",
            artifacts=[base / "参考文件"],
            root=repo,
            metrics={"period": f"{year}-{month:02d}"},
        ))

    if not expect_outputs:
        return results

    output_dir = base / "导出结果"
    expected_outputs = [
        output_dir / f"{year}年{month}月门店近效期预警考核核对.xlsx",
        output_dir / f"近效期明细查询_{year}年{month}月.xlsx",
        output_dir / f"门店天天销售汇总分析_{prev_year}年{prev_month}月.xlsx",
    ]
    bad = [p for p in expected_outputs if not _xlsx_ok(p)]
    if bad:
        results.append(_fail(
            skill,
            "outputs",
            f"expected kh output artifacts for {year}-{month:02d} are missing or invalid",
            artifacts=bad,
            root=repo,
            metrics={"period": f"{year}-{month:02d}"},
        ))
    else:
        results.append(_pass(
            skill,
            "outputs",
            f"kh output artifacts for {year}-{month:02d} are present",
            artifacts=expected_outputs,
            root=repo,
            metrics={"period": f"{year}-{month:02d}"},
        ))
    return results


def check_price(root: Path, *, expect_outputs: bool) -> list[CheckResult]:
    repo = root
    skill = "price-increase-analysis"
    base = repo / "skills" / "custom" / skill
    data_dir = base / "分析基础数据"
    results: list[CheckResult] = []

    required_patterns = {
        "采购计划明细": "*采购计划明细*.xls*",
        "商品采购计划": "*商品采购计划*.xls*",
        "咸阳售价": "*咸阳售价*.xls*",
        "医保限价集采目录": "*医保限价集采目录*.xls*",
    }
    found: list[Path] = []
    missing_labels: list[str] = []
    for label, pattern in required_patterns.items():
        item = _find_latest(data_dir, pattern)
        if item is None:
            missing_labels.append(label)
        else:
            found.append(item)
    if missing_labels:
        results.append(_fail(skill, "inputs", f"missing input files: {', '.join(missing_labels)}", artifacts=[data_dir], root=repo))
    else:
        results.append(_pass(skill, "inputs", "price analysis input files are present", artifacts=found, root=repo))

    if not expect_outputs:
        return results

    output_dir = base / "涨价分析结果"
    latest = _find_latest(output_dir, "涨价分析_*.xlsx")
    if latest is None or not _xlsx_ok(latest):
        results.append(_fail(skill, "outputs", "latest price analysis output is missing or invalid", artifacts=[output_dir], root=repo))
    else:
        results.append(_pass(skill, "outputs", "latest price analysis output is present", artifacts=[latest], root=repo))
    return results


def check_mt(root: Path, period: tuple[int, int], *, expect_outputs: bool) -> list[CheckResult]:
    repo = root
    skill = "mt-platform-report"
    base = repo / "skills" / "custom" / skill
    year, month = period
    results: list[CheckResult] = []

    data_dir = base / "美团基础数据"
    required_patterns = {
        "美团商品明细": "**/*商品明细*.xlsx",
        "美团账单详情": "**/*账单详情*.xlsx",
        "淘宝单供应商汇总": "**/*单供应商汇总*.xlsx",
        "淘宝订单明细": "**/*订单明细*.xlsx",
    }
    found: list[Path] = []
    missing_labels: list[str] = []
    for label, pattern in required_patterns.items():
        matches = [p for p in data_dir.glob(pattern) if p.is_file()]
        if matches:
            found.append(max(matches, key=lambda p: p.stat().st_mtime))
        else:
            missing_labels.append(label)
    if missing_labels:
        results.append(_fail(skill, "inputs", f"missing platform input files: {', '.join(missing_labels)}", artifacts=[data_dir], root=repo))
    else:
        results.append(_pass(skill, "inputs", "platform report input files are present", artifacts=found, root=repo))

    if not expect_outputs:
        return results

    report = base / "导出结果" / f"{year}第三方平台报表.xlsx"
    if _xlsx_ok(report):
        results.append(_pass(skill, "report_output", f"platform report workbook for {year}-{month:02d} is present", artifacts=[report], root=repo))
    else:
        results.append(_fail(skill, "report_output", f"platform report workbook for {year} is missing or invalid", artifacts=[report], root=repo))

    json_files = [
        base / ".work" / "data" / "erp_cost.json",
        base / ".work" / "data" / "zhongtai_orders.json",
    ]
    missing_json = [p for p in json_files if not _existing_file(p, min_bytes=2)]
    if missing_json:
        results.append(_fail(skill, "live_exports", "live export JSON artifacts are missing", artifacts=missing_json, root=repo))
    else:
        metrics = {p.stem: _count_json_rows(p) for p in json_files}
        status = "pass" if all(value > 0 for value in metrics.values()) else "fail"
        factory = _pass if status == "pass" else _fail
        results.append(factory(
            skill,
            "live_exports",
            "live export JSON artifacts have rows" if status == "pass" else "live export JSON artifacts are empty",
            artifacts=json_files,
            root=repo,
            metrics=metrics,
        ))
    return results


def check_zl(root: Path, task_month: tuple[int, int], *, expect_outputs: bool) -> list[CheckResult]:
    repo = root
    skill = "zl-warning-task"
    base = repo / "skills" / "custom" / skill
    year, month = task_month
    _, source_month = _previous_month(year, month)
    results: list[CheckResult] = []

    required = [
        base / "SKILL.md",
        base / ".work" / "confirm_warning_task.py",
        base / ".work" / "warning_task_export.py",
        base / ".work" / "dbcfg.json",
        base / ".work" / "assets" / "erp_export_sql" / "store_inventory.txt",
        base / ".work" / "assets" / "erp_export_sql" / "sales_detail.txt",
        base / ".work" / "assets" / "erp_export_sql" / "hq_inventory.txt",
    ]
    missing = [p for p in required if not _existing_file(p)]
    if missing:
        results.append(_fail(skill, "inputs", "required zl warning task files are missing", artifacts=missing, root=repo))
        return results

    skill_md = (base / "SKILL.md").read_text(encoding="utf-8", errors="ignore")
    required_markers = [
        "project: baixingle",
        "package: arkclaw-baixingle",
        "agent:baixingle:skill:run",
        "confirm_warning_task.py",
    ]
    missing_markers = [marker for marker in required_markers if marker not in skill_md]
    if missing_markers:
        results.append(_fail(
            skill,
            "manifest",
            f"missing manifest markers: {', '.join(missing_markers)}",
            artifacts=[base / "SKILL.md"],
            root=repo,
        ))
    else:
        results.append(_pass(skill, "manifest", "zl manifest declares baixingle runtime and permission", artifacts=[base / "SKILL.md"], root=repo))
    results.append(_pass(skill, "inputs", "static zl warning task inputs are present", artifacts=required, root=repo))

    input_workbooks = [
        p for p in base.rglob("*.xls*")
        if p.is_file() and ".work" not in p.parts and "导出结果" not in p.parts
    ]
    task_workbooks = [
        p for p in input_workbooks
        if f"{source_month}月" in p.name and "任务" in p.name
    ]
    if task_workbooks:
        results.append(_pass(
            skill,
            "monthly_task_workbook",
            f"found {source_month}月 task workbook for {year}-{month:02d} warning task",
            artifacts=task_workbooks,
            root=repo,
            metrics={"task_month": f"{year}-{month:02d}", "source_month": source_month, "task_files": len(task_workbooks)},
        ))
    else:
        results.append(_fail(
            skill,
            "monthly_task_workbook",
            f"missing {source_month}月 task workbook for {year}-{month:02d} warning task",
            artifacts=[base],
            root=repo,
            metrics={"task_month": f"{year}-{month:02d}", "source_month": source_month},
        ))

    if not expect_outputs:
        return results

    output_candidates = [
        p for p in base.rglob("*.xlsx")
        if p.is_file() and "导出结果" in p.parts
    ]
    output_label = f"{month}.1"
    matching_outputs = [p for p in output_candidates if output_label in p.name]
    latest = max(matching_outputs or output_candidates, key=lambda p: p.stat().st_mtime, default=None)
    if latest is None or not _xlsx_ok(latest):
        results.append(_fail(
            skill,
            "outputs",
            f"expected zl warning task output for {year}-{month:02d} is missing or invalid",
            artifacts=[base / "导出结果"],
            root=repo,
            metrics={"task_month": f"{year}-{month:02d}"},
        ))
    else:
        results.append(_pass(
            skill,
            "outputs",
            f"zl warning task output for {year}-{month:02d} is present",
            artifacts=[latest],
            root=repo,
            metrics={"task_month": f"{year}-{month:02d}", **_xlsx_sheet_metrics(latest)},
        ))
    return results


def check_yb(root: Path, period: tuple[int, int], *, expect_outputs: bool) -> list[CheckResult]:
    repo = root
    skill = "yb-medical-policy"
    base = repo / "skills" / "custom" / skill
    year, month = period
    range_key = _month_range_key(year, month)
    month_dir = f"{month}月"
    results: list[CheckResult] = []

    required = [
        base / "SKILL.md",
        base / ".work" / "run_medical_policy.js",
        base / ".work" / "fetch_sources.js",
        base / ".work" / "build_medical_reports.js",
        base / ".work" / "lib.js",
        base / ".work" / "dbcfg.json",
        base / ".work" / "package.json",
        base / "ERP导出sql" / "门店入口明细.txt",
        base / "ERP导出sql" / "总部库存门店销售查询（进价）.txt",
    ]
    missing = [p for p in required if not _existing_file(p)]
    if missing:
        results.append(_fail(skill, "inputs", "required yb runtime files are missing", artifacts=missing, root=repo))
        return results

    skill_md = (base / "SKILL.md").read_text(encoding="utf-8", errors="ignore")
    required_markers = [
        "project: baixingle",
        "package: arkclaw-baixingle",
        "agent:baixingle:skill:run",
        "run_medical_policy.js",
        "network_access: allowlist",
        "oracle://124.70.96.106:1521/server",
    ]
    missing_markers = [marker for marker in required_markers if marker not in skill_md]
    if missing_markers:
        results.append(_fail(
            skill,
            "manifest",
            f"missing manifest markers: {', '.join(missing_markers)}",
            artifacts=[base / "SKILL.md"],
            root=repo,
        ))
    else:
        results.append(_pass(skill, "manifest", "yb manifest declares project runtime and readonly Oracle allowlist", artifacts=[base / "SKILL.md"], root=repo))

    base_data = base / "医保基础数据"
    data_patterns = {
        "attachment1_sample": "附件1*样表*.xlsx",
        "attachment2_sample": "附件2*样表*.xlsx",
        "store_catalog": "*医保门店目录*.xls*",
        "parent_stamp": "ybgz.png",
    }
    found_data: list[Path] = []
    missing_labels: list[str] = []
    for label, pattern in data_patterns.items():
        item = _find_latest(base_data, pattern)
        if item is None:
            missing_labels.append(label)
        else:
            found_data.append(item)
    stamp_files = [p for p in base_data.glob("*.png") if p.is_file()]
    if len(stamp_files) < 4:
        missing_labels.append("district/store stamp images")
    else:
        found_data.extend(stamp_files[:4])
    if missing_labels:
        results.append(_fail(skill, "business_inputs", f"missing yb business inputs: {', '.join(missing_labels)}", artifacts=[base_data], root=repo))
    else:
        results.append(_pass(skill, "business_inputs", "yb samples, store catalog and stamp images are present", artifacts=found_data, root=repo))

    output_root = base / "导出结果"
    inbound = _find_latest(output_root, f"门店入口明细_{range_key}_*.csv")
    stock = _find_latest(output_root, f"总部库存门店销售查询（进价）_{range_key}_*.csv")
    bad_sources = [p for p in (inbound, stock) if p is None or not _existing_file(p, min_bytes=1024)]
    if bad_sources:
        artifacts = [p for p in (inbound, stock) if isinstance(p, Path)] or [output_root]
        results.append(_fail(
            skill,
            "monthly_source_exports",
            f"missing source exports for {year}-{month:02d}",
            artifacts=artifacts,
            root=repo,
            metrics={"period": f"{year}-{month:02d}", "range": range_key},
        ))
    else:
        assert inbound is not None and stock is not None
        results.append(_pass(
            skill,
            "monthly_source_exports",
            f"source exports for {year}-{month:02d} are present",
            artifacts=[inbound, stock],
            root=repo,
            metrics={"period": f"{year}-{month:02d}", "range": range_key, "inbound_bytes": inbound.stat().st_size, "stock_bytes": stock.stat().st_size},
        ))

    if not expect_outputs:
        return results

    report_files = sorted(
        p for p in output_root.glob(f"*/{month_dir}/附件*.xlsx")
        if p.is_file()
    )
    invalid_reports = [p for p in report_files if not _xlsx_ok(p)]
    if len(report_files) < 10 or invalid_reports:
        results.append(_fail(
            skill,
            "report_outputs",
            f"expected at least 10 yb xlsx reports for {year}-{month:02d}",
            artifacts=invalid_reports or report_files or [output_root],
            root=repo,
            metrics={"period": f"{year}-{month:02d}", "xlsx_count": len(report_files)},
        ))
    else:
        sample = max(report_files, key=lambda p: p.stat().st_size)
        results.append(_pass(
            skill,
            "report_outputs",
            f"yb xlsx reports for {year}-{month:02d} are present",
            artifacts=report_files,
            root=repo,
            metrics={"period": f"{year}-{month:02d}", "xlsx_count": len(report_files), **_xlsx_sheet_metrics(sample)},
        ))

    pdf_files = sorted(
        p for p in output_root.glob(f"*/{month_dir}/附件*.pdf")
        if p.is_file() and p.stat().st_size > 1024
    )
    if len(pdf_files) >= 8:
        results.append(_pass(
            skill,
            "pdf_outputs",
            f"yb pdf reports for {year}-{month:02d} are present",
            artifacts=pdf_files,
            root=repo,
            metrics={"period": f"{year}-{month:02d}", "pdf_count": len(pdf_files)},
        ))
    else:
        results.append(_warn(
            skill,
            "pdf_outputs",
            "yb pdf reports are incomplete; PDF export depends on WPS/LibreOffice, xlsx reports remain the hard regression gate",
            artifacts=pdf_files or [output_root],
            root=repo,
            metrics={"period": f"{year}-{month:02d}", "pdf_count": len(pdf_files)},
        ))
    return results


def check_near_expiry(root: Path, period: tuple[int, int], *, expect_outputs: bool) -> list[CheckResult]:
    repo = root
    skill = "near-expiry-policy"
    base = repo / "skills" / "custom" / skill
    year, month = period
    import calendar

    last_day = calendar.monthrange(year, month)[1]
    results: list[CheckResult] = []

    required = [
        base / "SKILL.md",
        base / ".work" / "run_near_expiry_policy.js",
        base / ".work" / "fetch_sources.js",
        base / ".work" / "build_policy_report.js",
        base / ".work" / "lib.js",
        base / ".work" / "dbcfg.json",
        base / ".work" / "package.json",
        base / "基础数据" / "门店近效期商品明细.txt",
        base / "基础数据" / "储备品种库存查询.txt",
    ]
    missing = [p for p in required if not _existing_file(p)]
    if missing:
        results.append(_fail(skill, "inputs", "required near-expiry runtime files are missing", artifacts=missing, root=repo))
        return results

    skill_md = (base / "SKILL.md").read_text(encoding="utf-8", errors="ignore")
    required_markers = [
        "project: baixingle",
        "package: arkclaw-baixingle",
        "agent:baixingle:skill:run",
        "run_near_expiry_policy.js",
        "network_access: allowlist",
        "oracle://124.70.96.106:1521/server",
    ]
    missing_markers = [marker for marker in required_markers if marker not in skill_md]
    if missing_markers:
        results.append(_fail(
            skill,
            "manifest",
            f"missing manifest markers: {', '.join(missing_markers)}",
            artifacts=[base / "SKILL.md"],
            root=repo,
        ))
    else:
        results.append(_pass(skill, "manifest", "near-expiry manifest declares project runtime and readonly Oracle allowlist", artifacts=[base / "SKILL.md"], root=repo))

    wrapper = (base / ".work" / "run_near_expiry_policy.js").read_text(encoding="utf-8", errors="ignore")
    wrapper_markers = [
        "_staging",
        "near_expiry_source_batch_",
        "VANGO_SKILL_RESULT_JSON",
        "run_near_expiry_policy.js",
        "output target:",
    ]
    missing_wrapper_markers = [marker for marker in wrapper_markers if marker not in wrapper]
    if missing_wrapper_markers:
        results.append(_fail(
            skill,
            "wrapper",
            f"missing wrapper markers: {', '.join(missing_wrapper_markers)}",
            artifacts=[base / ".work" / "run_near_expiry_policy.js"],
            root=repo,
        ))
    else:
        results.append(_pass(
            skill,
            "wrapper",
            "near-expiry wrapper handles staging, promotion and artifact result JSON",
            artifacts=[base / ".work" / "run_near_expiry_policy.js"],
            root=repo,
        ))

    output_root = base / "导出结果"
    source = _find_latest(output_root, "门店近效期商品明细_*.xlsx")
    if source is None or not _xlsx_ok(source):
        results.append(_fail(
            skill,
            "source_export",
            "latest near-expiry source export is missing or invalid",
            artifacts=[output_root],
            root=repo,
            metrics={"period": f"{year}-{month:02d}"},
        ))
    else:
        results.append(_pass(
            skill,
            "source_export",
            "latest near-expiry source export is present",
            artifacts=[source],
            root=repo,
            metrics={"period": f"{year}-{month:02d}", "bytes": source.stat().st_size},
        ))

    if not expect_outputs:
        return results

    report = output_root / f"{month}月预警及近效期政策设置（{month}.1-{month}.{last_day}号）.xlsx"
    if not _xlsx_ok(report):
        results.append(_fail(
            skill,
            "report_output",
            f"near-expiry policy report for {year}-{month:02d} is missing or invalid",
            artifacts=[report],
            root=repo,
            metrics={"period": f"{year}-{month:02d}"},
        ))
    else:
        results.append(_pass(
            skill,
            "report_output",
            f"near-expiry policy report for {year}-{month:02d} is present",
            artifacts=[report],
            root=repo,
            metrics={"period": f"{year}-{month:02d}", **_xlsx_sheet_metrics(report)},
        ))
    return results


def check_ps_delivery(root: Path, period: tuple[int, int], *, expect_outputs: bool) -> list[CheckResult]:
    repo = root
    skill = "ps-delivery-report"
    base = repo / "skills" / "custom" / skill
    year, month = period
    results: list[CheckResult] = []

    required = [
        base / "SKILL.md",
        base / ".work" / "run_delivery_report.js",
        base / ".work" / "fetch_aggregates.js",
        base / ".work" / "build_report.js",
        base / ".work" / "fetch_sources.js",
        base / ".work" / "export_verify.js",
        base / ".work" / "lib.js",
        base / ".work" / "dbcfg.json",
        base / ".work" / "package.json",
        base / ".work" / "templates" / "配送部样表.template.xlsx",
        base / "配送ERP导出sql" / "门店订货计划明细.txt",
        base / "配送ERP导出sql" / "销售出库明细.txt",
    ]
    missing = [p for p in required if not _existing_file(p)]
    if missing:
        results.append(_fail(skill, "inputs", "required ps delivery runtime files are missing", artifacts=missing, root=repo))
        return results

    skill_md = (base / "SKILL.md").read_text(encoding="utf-8", errors="ignore")
    required_markers = [
        "project: baixingle",
        "package: arkclaw-baixingle",
        "agent:baixingle:skill:run",
        "run_delivery_report.js",
        "network_access: allowlist",
        "oracle://124.70.96.106:1521/server",
    ]
    missing_markers = [marker for marker in required_markers if marker not in skill_md]
    if missing_markers:
        results.append(_fail(
            skill,
            "manifest",
            f"missing manifest markers: {', '.join(missing_markers)}",
            artifacts=[base / "SKILL.md"],
            root=repo,
        ))
    else:
        results.append(_pass(skill, "manifest", "ps delivery manifest declares project runtime and readonly Oracle allowlist", artifacts=[base / "SKILL.md"], root=repo))

    wrapper = (base / ".work" / "run_delivery_report.js").read_text(encoding="utf-8", errors="ignore")
    wrapper_markers = [
        "fetch_aggregates.js",
        "build_report.js",
        "backupFile",
        "restoreBackup",
        "VANGO_SKILL_RESULT_JSON",
        "配送部样表.xlsx",
    ]
    missing_wrapper_markers = [marker for marker in wrapper_markers if marker not in wrapper]
    if missing_wrapper_markers:
        results.append(_fail(
            skill,
            "wrapper",
            f"missing wrapper markers: {', '.join(missing_wrapper_markers)}",
            artifacts=[base / ".work" / "run_delivery_report.js"],
            root=repo,
        ))
    else:
        results.append(_pass(
            skill,
            "wrapper",
            "ps delivery wrapper handles aggregate fetch, report build, rollback and artifact JSON",
            artifacts=[base / ".work" / "run_delivery_report.js"],
            root=repo,
        ))

    aggregate = base / ".work" / "tmp" / "aggregates.json"
    if not _existing_file(aggregate, min_bytes=10):
        results.append(_fail(
            skill,
            "aggregates",
            f"missing aggregate snapshot for {year}-{month:02d}",
            artifacts=[aggregate],
            root=repo,
            metrics={"period": f"{year}-{month:02d}"},
        ))
    else:
        try:
            data = json.loads(aggregate.read_text(encoding="utf-8"))
            sales_groups = sum(len(value or {}) for value in (data.get("sales") or {}).values())
            order_groups = sum(len(value or {}) for value in (data.get("order") or {}).values())
            report_label = str(data.get("reportLabel") or "")
        except Exception:
            sales_groups = 0
            order_groups = 0
            report_label = ""
        if sales_groups <= 0 or order_groups <= 0 or f"{year}年{month}月" not in report_label:
            results.append(_fail(
                skill,
                "aggregates",
                f"aggregate snapshot for {year}-{month:02d} is invalid",
                artifacts=[aggregate],
                root=repo,
                metrics={"period": f"{year}-{month:02d}", "sales_groups": sales_groups, "order_groups": order_groups, "report_label": report_label},
            ))
        else:
            results.append(_pass(
                skill,
                "aggregates",
                f"aggregate snapshot for {year}-{month:02d} is present",
                artifacts=[aggregate],
                root=repo,
                metrics={"period": f"{year}-{month:02d}", "sales_groups": sales_groups, "order_groups": order_groups, "report_label": report_label},
            ))

    if not expect_outputs:
        return results

    report = base / "配送导出结果" / "配送部样表.xlsx"
    if not _xlsx_ok(report):
        results.append(_fail(
            skill,
            "report_output",
            f"ps delivery report for {year}-{month:02d} is missing or invalid",
            artifacts=[report],
            root=repo,
            metrics={"period": f"{year}-{month:02d}"},
        ))
    else:
        results.append(_pass(
            skill,
            "report_output",
            f"ps delivery report for {year}-{month:02d} is present",
            artifacts=[report],
            root=repo,
            metrics={"period": f"{year}-{month:02d}", **_xlsx_sheet_metrics(report)},
        ))
    return results


def check_jichuxinxi(root: Path) -> list[CheckResult]:
    repo = root
    skill = "jichuxinxi"
    base = repo / "skills" / "custom" / skill
    wrapper = base / ".work" / "run_jichuxinxi_stage1.py"
    results: list[CheckResult] = []

    required = [
        base / "SKILL.md",
        base / "_core.py",
        base / "_build.py",
        base / "_report.py",
        base / "_revalidate.py",
        base / "scripts" / "run_report.py",
        base / "scripts" / "run_revalidate.py",
        base / "文档" / "执行流程提示词.md",
        wrapper,
    ]
    missing = [p for p in required if not _existing_file(p)]
    if missing:
        results.append(_fail(skill, "inputs", "required jichuxinxi stage-1 files are missing", artifacts=missing, root=repo))
        return results
    results.append(_pass(skill, "inputs", "jichuxinxi ArkClaw bundle and stage-1 wrapper are present", artifacts=required, root=repo))

    skill_md = (base / "SKILL.md").read_text(encoding="utf-8", errors="ignore")
    required_markers = [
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
    ]
    missing_markers = [marker for marker in required_markers if marker not in skill_md]
    if missing_markers:
        results.append(_fail(
            skill,
            "manifest",
            f"missing manifest/control markers: {', '.join(missing_markers)}",
            artifacts=[base / "SKILL.md"],
            root=repo,
        ))
    else:
        results.append(_pass(skill, "manifest", "jichuxinxi manifest declares controlled stage-1 HR/payroll gate", artifacts=[base / "SKILL.md"], root=repo))

    wrapper_text = wrapper.read_text(encoding="utf-8", errors="ignore")
    wrapper_markers = [
        "HR_ROOT is required",
        "manifest.json",
        "contains_real_personal_data",
        "TASK_WORKBOOK",
        "acquire_lock",
        "backup_targets",
        "restore_backups",
        "pending_review",
        "VANGO_SKILL_RESULT_JSON",
        "stage2_unlock",
    ]
    missing_wrapper_markers = [marker for marker in wrapper_markers if marker not in wrapper_text]
    if missing_wrapper_markers:
        results.append(_fail(
            skill,
            "wrapper",
            f"missing wrapper markers: {', '.join(missing_wrapper_markers)}",
            artifacts=[wrapper],
            root=repo,
        ))
    else:
        results.append(_pass(skill, "wrapper", "stage-1 wrapper handles fail-closed, lock, backup, rollback and pending review", artifacts=[wrapper], root=repo))

    try:
        proc = subprocess.run(
            [sys.executable, str(wrapper), "run", "--period", "2026-06"],
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        combined = f"{proc.stdout}\n{proc.stderr}"
    except Exception as exc:  # noqa: BLE001
        results.append(_fail(skill, "fail_closed", f"wrapper fail-closed smoke could not run: {exc}", artifacts=[wrapper], root=repo))
    else:
        if proc.returncode == 0 or "failed_closed" not in combined or "stage2_unlock" not in combined or "HR_ROOT is required" not in combined:
            results.append(_fail(
                skill,
                "fail_closed",
                "wrapper must fail closed without HR_ROOT and keep stage2 locked",
                artifacts=[wrapper],
                root=repo,
                metrics={"returncode": proc.returncode},
            ))
        else:
            results.append(_pass(
                skill,
                "fail_closed",
                "wrapper fails closed without controlled HR_ROOT and keeps stage2 locked",
                artifacts=[wrapper],
                root=repo,
                metrics={"returncode": proc.returncode},
            ))
    return results


def check_yejijisuan(root: Path) -> list[CheckResult]:
    repo = root
    skill = "yejijisuan"
    base = repo / "skills" / "custom" / skill
    wrapper = base / ".work" / "run_yejijisuan_stage2.py"
    results: list[CheckResult] = []

    required = [
        base / "SKILL.md",
        base / "run.py",
        base / "confirm.py",
        base / "xiaoshoushuju" / "scripts" / "run_pipeline.py",
        base / "jichushuju" / "scripts" / "run_pipeline.py",
        base / "jixiaoticheng" / "scripts" / "run_salary.py",
        base / "caiwubiao" / "scripts" / "run_caiwubiao.py",
        base / "文档" / "执行流程提示词.md",
        wrapper,
    ]
    missing = [p for p in required if not _existing_file(p)]
    if missing:
        results.append(_fail(skill, "inputs", "required yejijisuan stage-2 files are missing", artifacts=missing, root=repo))
        return results
    results.append(_pass(skill, "inputs", "yejijisuan ArkClaw bundle and stage-2 wrapper are present", artifacts=required, root=repo))

    skill_md = (base / "SKILL.md").read_text(encoding="utf-8", errors="ignore")
    required_markers = [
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
    ]
    missing_markers = [marker for marker in required_markers if marker not in skill_md]
    if missing_markers:
        results.append(_fail(
            skill,
            "manifest",
            f"missing manifest/control markers: {', '.join(missing_markers)}",
            artifacts=[base / "SKILL.md"],
            root=repo,
        ))
    else:
        results.append(_pass(skill, "manifest", "yejijisuan manifest declares controlled stage-2 HR/payroll background gate", artifacts=[base / "SKILL.md"], root=repo))

    wrapper_text = wrapper.read_text(encoding="utf-8", errors="ignore")
    wrapper_markers = [
        "DATA_ROOT is required",
        "manifest.stage2_allowed",
        "review status must be approved",
        "EXPLICIT_STAGE2_TRIGGERS",
        "TASK_WORKBOOK",
        "MERGED_WORKBOOK",
        "acquire_lock",
        "backup_targets",
        "restore_backups",
        "stage2_succeeded",
        "stage2_failed",
        "VANGO_SKILL_RESULT_JSON",
    ]
    missing_wrapper_markers = [marker for marker in wrapper_markers if marker not in wrapper_text]
    if missing_wrapper_markers:
        results.append(_fail(
            skill,
            "wrapper",
            f"missing wrapper markers: {', '.join(missing_wrapper_markers)}",
            artifacts=[wrapper],
            root=repo,
        ))
    else:
        results.append(_pass(skill, "wrapper", "stage-2 wrapper handles review gate, explicit trigger, lock, backup, rollback and artifact JSON", artifacts=[wrapper], root=repo))

    try:
        proc = subprocess.run(
            [sys.executable, str(wrapper), "run", "--period", "2026-06", "--trigger", "审核已通过，执行阶段二"],
            cwd=str(repo),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
        combined = f"{proc.stdout}\n{proc.stderr}"
    except Exception as exc:  # noqa: BLE001
        results.append(_fail(skill, "fail_closed", f"wrapper fail-closed smoke could not run: {exc}", artifacts=[wrapper], root=repo))
    else:
        if proc.returncode == 0 or "failed_closed" not in combined or "DATA_ROOT is required" not in combined:
            results.append(_fail(
                skill,
                "fail_closed",
                "wrapper must fail closed without DATA_ROOT",
                artifacts=[wrapper],
                root=repo,
                metrics={"returncode": proc.returncode},
            ))
        else:
            results.append(_pass(
                skill,
                "fail_closed",
                "wrapper fails closed without controlled DATA_ROOT",
                artifacts=[wrapper],
                root=repo,
                metrics={"returncode": proc.returncode},
            ))
    return results


def check_background_jobs_platform(root: Path) -> list[CheckResult]:
    repo = root
    skill = "platform-background-jobs"
    results: list[CheckResult] = []
    required = [
        repo / "vango_harness" / "tools" / "artifacts.py",
        repo / "vango_harness" / "tools" / "background_jobs.py",
        repo / "app" / "gateway" / "main.py",
        repo / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "chat" / "ArtifactCards.vue",
        repo / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "chat" / "artifactDownload.ts",
        repo / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "chat" / "artifactDownload.test.ts",
        repo / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "chat" / "BackgroundJobsPage.vue",
        repo / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "chat" / "MessageItem.vue",
        repo / "tests" / "test_background_skill_jobs.py",
        repo / "tests" / "test_background_job_api.py",
        repo / "tests" / "test_skill_artifacts.py",
    ]
    missing = [p for p in required if not _existing_file(p)]
    if missing:
        results.append(_fail(skill, "surface", "background job platform files are missing", artifacts=missing, root=repo))
        return results

    marker_specs = [
        (repo / "app" / "gateway" / "main.py", [
            '@app.get("/v1/background-jobs")',
            '@app.get("/v1/background-jobs/{job_id}")',
            '@app.post("/v1/background-jobs/{job_id}/cancel")',
            '@app.get("/v1/skill-artifacts/download")',
            "_reconcile_background_job_rows",
            "orphaned_after_backend_restart_no_live_process",
            '"status": "interrupted"',
        ]),
        (repo / "vango_harness" / "tools" / "artifacts.py", [
            "VANGO_SKILL_RESULT_JSON:",
            "collect_output_artifacts",
            "artifact_download_url",
        ]),
        (repo / "vango_harness" / "tools" / "builtins" / "skill_script.py", [
            "background_job",
            "status_url",
            "cancel_url",
            "artifacts",
        ]),
        (repo / "vango_harness" / "tools" / "background_jobs.py", [
            "collect_output_artifacts",
            "background_job_finished",
        ]),
        (repo / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "chat" / "index.vue", [
            "BackgroundJobsPage",
            "openBackgroundJobs",
            "downloadArtifact",
            "downloadArtifactBlob",
        ]),
        (repo / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "chat" / "artifactDownload.ts", [
            "downloadArtifactBlob",
            "createObjectURL",
            "anchor.click",
            "revokeObjectURL",
        ]),
        (repo / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "chat" / "artifactDownload.test.ts", [
            "downloads a declared artifact",
            "artifact_not_declared",
        ]),
        (repo / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "chat" / "MessageItem.vue", [
            "ArtifactCards",
            "downloadArtifact",
        ]),
        (repo / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "chat" / "BackgroundJobsPage.vue", [
            "jobArtifacts",
            "ArtifactCards",
            "canRetry",
            "已中断 / 可重试",
        ]),
        (repo / "skills" / "custom" / "yb-medical-policy" / "SKILL.md", [
            "refresh:",
            "background: true",
            "timeout_s: 1800",
        ]),
        (repo / "skills" / "custom" / "yb-medical-policy" / ".work" / "run_medical_policy.js", [
            "_staging",
            "quarantineStagingDir",
            "promoteFetchedSources",
            "state: 'promoting'",
            "state: 'complete'",
            "yb_source_batch_",
            "latestCompleteSourceBatch",
            "latestIncompleteBatchPrevious",
        ]),
        (repo / "skills" / "custom" / "yb-medical-policy" / ".work" / "fetch_sources.js", [
            ".part-${process.pid}",
            "fs.renameSync(partPath, outPath)",
        ]),
        (repo / "skills" / "custom" / "yb-medical-policy" / ".work" / "build_medical_reports.js", [
            "latestCompleteSourceBatchFile",
            "yb_source_batch_",
        ]),
    ]
    missing_markers: list[str] = []
    for path, markers in marker_specs:
        text = path.read_text(encoding="utf-8", errors="ignore") if path.is_file() else ""
        for marker in markers:
            if marker not in text:
                missing_markers.append(f"{_rel(path, repo)}::{marker}")
    if missing_markers:
        results.append(_fail(
            skill,
            "markers",
            "background job platform markers are incomplete",
            artifacts=[p for p, _ in marker_specs],
            root=repo,
            metrics={"missing_markers": len(missing_markers), "first_missing": missing_markers[0]},
        ))
    else:
        results.append(_pass(
            skill,
            "markers",
            "background job and artifact download API, UI, tests and yb refresh background markers are present",
            artifacts=required,
            root=repo,
            metrics={
                "api_test": True,
                "artifact_download": True,
                "ui_entry": True,
                "orphan_reconcile": True,
                "yb_refresh_background": True,
                "atomic_csv": True,
                "batch_atomic": True,
            },
        ))
    return results


def collect_results(root: Path, *, kh_period: tuple[int, int], mt_period: tuple[int, int],
                    zl_task_month: tuple[int, int] | None = None,
                    yb_period: tuple[int, int] | None = None,
                    near_expiry_period: tuple[int, int] | None = None,
                    ps_period: tuple[int, int] | None = None,
                    expect_outputs: bool = True,
                    include_zl: bool = True,
                    include_yb: bool = True,
                    include_near_expiry: bool = True,
                    include_ps: bool = True,
                    include_jichuxinxi: bool = False,
                    include_yejijisuan: bool = False) -> list[CheckResult]:
    results: list[CheckResult] = []
    results.extend(check_background_jobs_platform(root))
    results.extend(check_kh(root, kh_period, expect_outputs=expect_outputs))
    results.extend(check_price(root, expect_outputs=expect_outputs))
    results.extend(check_mt(root, mt_period, expect_outputs=expect_outputs))
    if include_zl:
        results.extend(check_zl(root, zl_task_month or _period(DEFAULT_ZL_TASK_MONTH), expect_outputs=expect_outputs))
    if include_yb:
        results.extend(check_yb(root, yb_period or _period(DEFAULT_YB_PERIOD), expect_outputs=expect_outputs))
    if include_near_expiry:
        results.extend(check_near_expiry(root, near_expiry_period or _period(DEFAULT_NEAR_EXPIRY_PERIOD), expect_outputs=expect_outputs))
    if include_ps:
        results.extend(check_ps_delivery(root, ps_period or _period(DEFAULT_PS_PERIOD), expect_outputs=expect_outputs))
    if include_jichuxinxi:
        results.extend(check_jichuxinxi(root))
    if include_yejijisuan:
        results.extend(check_yejijisuan(root))
    return results


def _print_human(results: list[CheckResult]) -> None:
    for item in results:
        marker = {"pass": "PASS", "warn": "WARN", "fail": "FAIL"}[item.status]
        print(f"[{marker}] {item.skill}::{item.check} - {item.message}")
        if item.metrics:
            print(f"        metrics: {json.dumps(item.metrics, ensure_ascii=False)}")
        for artifact in item.artifacts[:8]:
            print(f"        - {artifact}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Baixingle skill regression checks.")
    parser.add_argument("--root", default=".", help="VangoAgent repository root.")
    parser.add_argument("--kh-period", default=DEFAULT_KH_PERIOD, type=_period, help="kh assessment period, YYYY-MM.")
    parser.add_argument("--mt-period", default=DEFAULT_MT_PERIOD, type=_period, help="platform report period, YYYY-MM.")
    parser.add_argument("--zl-task-month", default=DEFAULT_ZL_TASK_MONTH, type=_period, help="zl warning task month, YYYY-MM.")
    parser.add_argument("--yb-period", default=DEFAULT_YB_PERIOD, type=_period, help="yb medical policy report period, YYYY-MM.")
    parser.add_argument("--near-expiry-period", default=DEFAULT_NEAR_EXPIRY_PERIOD, type=_period, help="near-expiry policy report period, YYYY-MM.")
    parser.add_argument("--ps-period", default=DEFAULT_PS_PERIOD, type=_period, help="ps delivery report period, YYYY-MM.")
    parser.add_argument("--skip-zl", action="store_true", help="Skip zl-warning-task checks.")
    parser.add_argument("--skip-yb", action="store_true", help="Skip yb-medical-policy checks.")
    parser.add_argument("--skip-near-expiry", action="store_true", help="Skip near-expiry-policy checks.")
    parser.add_argument("--skip-ps", action="store_true", help="Skip ps-delivery-report checks.")
    parser.add_argument("--include-jichuxinxi", action="store_true", help="Include controlled jichuxinxi stage-1 gate checks; does not require HR_ROOT data.")
    parser.add_argument("--include-yejijisuan", action="store_true", help="Include controlled yejijisuan stage-2 gate checks; does not require DATA_ROOT data.")
    parser.add_argument("--no-expect-outputs", action="store_true", help="Only check inputs, skip generated artifact checks.")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    results = collect_results(
        root,
        kh_period=args.kh_period,
        mt_period=args.mt_period,
        zl_task_month=args.zl_task_month,
        yb_period=args.yb_period,
        near_expiry_period=args.near_expiry_period,
        ps_period=args.ps_period,
        expect_outputs=not args.no_expect_outputs,
        include_zl=not args.skip_zl,
        include_yb=not args.skip_yb,
        include_near_expiry=not args.skip_near_expiry,
        include_ps=not args.skip_ps,
        include_jichuxinxi=args.include_jichuxinxi,
        include_yejijisuan=args.include_yejijisuan,
    )
    if args.json:
        print(json.dumps([asdict(item) for item in results], ensure_ascii=False, indent=2))
    else:
        _print_human(results)
    return 1 if any(item.status == "fail" for item in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
