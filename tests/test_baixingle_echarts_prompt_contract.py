from __future__ import annotations

import json
import re
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]

BAIXINGLE_ECHARTS_SKILLS = {
    "baixingle-assistant": REPO_ROOT / "skills" / "baixingle-assistant" / "SKILL.md",
    "kh-expiry-assessment": REPO_ROOT / "skills" / "custom" / "kh-expiry-assessment" / "SKILL.md",
    "price-increase-analysis": REPO_ROOT / "skills" / "custom" / "price-increase-analysis" / "SKILL.md",
    "mt-platform-report": REPO_ROOT / "skills" / "custom" / "mt-platform-report" / "SKILL.md",
    "zl-warning-task": REPO_ROOT / "skills" / "custom" / "zl-warning-task" / "SKILL.md",
    "yb-medical-policy": REPO_ROOT / "skills" / "custom" / "yb-medical-policy" / "SKILL.md",
    "near-expiry-policy": REPO_ROOT / "skills" / "custom" / "near-expiry-policy" / "SKILL.md",
    "ps-delivery-report": REPO_ROOT / "skills" / "custom" / "ps-delivery-report" / "SKILL.md",
}

COMMON_CONTRACT_MARKERS = [
    "## 图表输出（ECharts）",
    "```echarts",
    "图文并茂",
    "ASCII",
    "不能用 ASCII",
    "合法 JSON",
    "没有结构化数值",
    "不能编造",
]


def _read_skill(name: str) -> str:
    return BAIXINGLE_ECHARTS_SKILLS[name].read_text(encoding="utf-8")


def test_baixingle_skills_define_echarts_output_contract():
    for name, path in BAIXINGLE_ECHARTS_SKILLS.items():
        text = path.read_text(encoding="utf-8")
        missing = [marker for marker in COMMON_CONTRACT_MARKERS if marker not in text]

        assert not missing, f"{name} missing ECharts contract markers: {missing}"


def test_baixingle_echarts_contract_examples_are_valid_json():
    block_pattern = re.compile(r"```echarts\s*\n(?P<option>[\s\S]*?)\n```")

    for name in BAIXINGLE_ECHARTS_SKILLS:
        text = _read_skill(name)
        match = block_pattern.search(text)

        assert match, f"{name} missing ```echarts fenced block"
        json.loads(match.group("option"))


def test_ps_delivery_report_requires_business_echarts_templates():
    text = _read_skill("ps-delivery-report")
    markers = [
        "## 配送图表模板（ECharts）",
        ".work/tmp/aggregates.json",
        "配送部样表.xlsx",
        "至少 3 个 `echarts` 图表",
        "金额三期对比",
        "商品线完成金额结构",
        "配送率排行",
        "计划 vs 完成条数对比",
        "不得只输出 ASCII 条形图",
        "不得估算",
    ]
    missing = [marker for marker in markers if marker not in text]

    assert not missing, f"ps-delivery-report missing template markers: {missing}"
