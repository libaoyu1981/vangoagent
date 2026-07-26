from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from openpyxl import Workbook


REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_kh_module():
    path = REPO_ROOT / "skills" / "custom" / "kh-expiry-assessment" / ".work" / "kh_expiry_assessment.py"
    spec = importlib.util.spec_from_file_location("kh_expiry_assessment", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_load_tasks_accepts_sales_task_sheet_without_month_prefix(tmp_path):
    ref = tmp_path / "参考文件"
    ref.mkdir()
    workbook = ref / "6月各项任务下发.xlsx"

    wb = Workbook()
    ws = wb.active
    ws.title = "销售任务"
    ws.append([
        "门店编码",
        "门店名称",
        "战区",
        "军团",
        "行政区域",
        "近效期任务",
        "红色任务",
        "橙色任务",
        "黄色任务",
    ])
    ws.append(["003", "第三分店", "数智1战区", "数智军团", "渭城", 8000, 5291, 13186, 1000])
    wb.save(workbook)

    kh = _load_kh_module()
    tasks, task_path = kh.load_tasks(tmp_path, 2026, 6, None)

    assert task_path == workbook
    assert len(tasks) == 1
    row = tasks.iloc[0]
    assert row["门店编码"] == "003"
    assert row["近效期"] == 8000
    assert row["红色预警"] == 5291
    assert row["橙色预警"] == 13186
    assert row["黄色预警"] == 1000
