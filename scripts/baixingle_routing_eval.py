from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

import yaml


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CASES = ROOT / "evals" / "skills" / "baixingle_routing.jsonl"
DEFAULT_ASSISTANT_SKILL = ROOT / "skills" / "baixingle-assistant" / "SKILL.md"

EXPECTED_SKILLS = {
    "kh-expiry-assessment",
    "price-increase-analysis",
    "mt-platform-report",
    "zl-warning-task",
    "yb-medical-policy",
    "near-expiry-policy",
    "ps-delivery-report",
}
REQUIRED_TAGS_PER_SKILL = {"synonym", "month_format", "typo", "fuzzy", "cross_skill"}
LIVE_ENTRYPOINTS = {"refresh", "export", "fetch_sources"}


@dataclass(frozen=True)
class RoutingCase:
    id: str
    question: str
    expected_skill: str
    expected_entrypoint: str
    expected_period: str | None
    expected_task_month: str | None
    allow_live_refresh: bool
    expected_artifact_types: tuple[str, ...]
    tags: tuple[str, ...]
    note: str = ""


@dataclass(frozen=True)
class RouteDecision:
    skill: str
    entrypoint: str
    period: str | None = None
    task_month: str | None = None
    allow_live_refresh: bool = False
    artifact_types: tuple[str, ...] = ()


@dataclass
class CheckResult:
    case_id: str
    status: str
    message: str
    metrics: dict[str, str | int | bool] = field(default_factory=dict)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", text.lower())


def _contains_any(text: str, needles: Iterable[str]) -> bool:
    return any(needle in text for needle in needles)


def _remove_negated_markers(text: str) -> str:
    markers = {
        "预警政策",
        "近效期政策",
        "政策设置表",
        "预警任务",
        "考核核对",
        "考核核兑",
        "近效期明细",
        "近效期考核",
        "医保报表",
        "医保数据",
        "医保",
        "涨价分析",
        "涨价",
        "配送部报表",
        "配送率",
        "配送",
        "平台报表",
        "第三方平台",
    }
    cleaned = text
    for marker in sorted(markers, key=len, reverse=True):
        for prefix in ("而不是", "不是", "不要", "并非", "非"):
            cleaned = cleaned.replace(f"{prefix}{marker}", "")
    return cleaned


def extract_period(question: str) -> str | None:
    text = _normalize(question)
    patterns = [
        r"(?P<year>20\d{2})年(?P<month>\d{1,2})月",
        r"(?P<year>20\d{2})[-/.](?P<month>\d{1,2})",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if not match:
            continue
        month = int(match.group("month"))
        if 1 <= month <= 12:
            return f"{match.group('year')}-{month:02d}"
    return None


def route_question(question: str) -> RouteDecision:
    text = _normalize(question)
    route_text = _remove_negated_markers(text)
    period = extract_period(question)
    live = _contains_any(route_text, ["重新取数", "重新导出", "刷新", "直连", "live", "重新拉取", "拉取"])

    price_markers = ["涨价", "调价", "涨浮", "现进价", "供应商报价", "商品部意见", "物价科意见", "降价", "涨价分折"]
    if _contains_any(route_text, price_markers):
        return RouteDecision(
            "price-increase-analysis",
            "analyze",
            period=period,
            artifact_types=("xlsx",),
        )

    near_markers = ["预警政策", "近效期政策", "政策设置表", "预警及近效期政策", "近效期政册", "政册设置表"]
    if _contains_any(route_text, near_markers):
        return RouteDecision(
            "near-expiry-policy",
            "refresh" if live else "run",
            period=period,
            allow_live_refresh=live,
            artifact_types=("xlsx", "json"),
        )

    kh_markers = ["近效期预警考核", "考核核对", "考核核兑", "近效期明细", "kh", "khagent", "门店考核", "近效期考核"]
    if _contains_any(route_text, kh_markers):
        return RouteDecision(
            "kh-expiry-assessment",
            "report",
            period=period,
            artifact_types=("xlsx",),
        )

    zl_markers = ["预警任务", "预警任物", "任务确定", "月度预警任务", "红色预警任务", "橙色预警任务", "黄色预警任务"]
    if _contains_any(route_text, zl_markers):
        return RouteDecision(
            "zl-warning-task",
            "confirm",
            task_month=period,
            artifact_types=("xlsx",),
        )

    yb_markers = ["医保", "医包", "医保数据", "医保报表", "医保采销", "医保药品价格监测", "医保政策监测"]
    if _contains_any(route_text, yb_markers):
        return RouteDecision(
            "yb-medical-policy",
            "refresh" if live else "run",
            period=period,
            allow_live_refresh=live,
            artifact_types=("xlsx", "pdf", "csv", "json"),
        )

    ps_detail_markers = ["配送明细", "原始明细", "销售出库明细", "门店订货计划明细"]
    ps_markers = ["配送", "陪送", "配送数据", "配送部报表", "配送率", "请货计划配送率", "请货计划"]
    if _contains_any(route_text, ps_detail_markers):
        return RouteDecision(
            "ps-delivery-report",
            "fetch_sources",
            period=period,
            allow_live_refresh=True,
            artifact_types=("csv", "xlsx"),
        )
    if _contains_any(route_text, ps_markers):
        return RouteDecision(
            "ps-delivery-report",
            "run",
            period=period,
            artifact_types=("xlsx", "json"),
        )

    mt_markers = ["第三方平台", "平台报表", "平台订单", "外卖订单", "美团", "淘宝闪购", "京东", "门管部月报", "淘包"]
    if _contains_any(route_text, mt_markers):
        entrypoint = "export" if live or _contains_any(route_text, ["导出平台基础数据", "导出平台数据"]) else "compute"
        return RouteDecision(
            "mt-platform-report",
            entrypoint,
            period=period,
            allow_live_refresh=entrypoint == "export",
            artifact_types=("json",) if entrypoint == "export" else ("xlsx",),
        )

    return RouteDecision("baixingle-assistant", "clarify", period=period)


def load_cases(path: Path = DEFAULT_CASES) -> list[RoutingCase]:
    cases: list[RoutingCase] = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        data = json.loads(line)
        try:
            cases.append(
                RoutingCase(
                    id=str(data["id"]),
                    question=str(data["question"]),
                    expected_skill=str(data["expected_skill"]),
                    expected_entrypoint=str(data["expected_entrypoint"]),
                    expected_period=data.get("expected_period"),
                    expected_task_month=data.get("expected_task_month"),
                    allow_live_refresh=bool(data["allow_live_refresh"]),
                    expected_artifact_types=tuple(str(item) for item in data["expected_artifact_types"]),
                    tags=tuple(str(item) for item in data["tags"]),
                    note=str(data.get("note") or ""),
                )
            )
        except KeyError as exc:
            raise ValueError(f"{path}:{lineno} missing required key {exc}") from exc
    return cases


def _frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    if not match:
        return {}
    data = yaml.safe_load(match.group(1)) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} frontmatter must be a YAML mapping")
    return data


def load_declared_entrypoints(root: Path = ROOT) -> dict[str, set[str]]:
    entrypoints: dict[str, set[str]] = {}
    for skill in EXPECTED_SKILLS:
        manifest = _frontmatter(root / "skills" / "custom" / skill / "SKILL.md")
        runtime = (((manifest.get("metadata") or {}).get("vango") or {}).get("runtime") or {})
        raw = runtime.get("entrypoints") or {}
        entrypoints[skill] = set(raw) if isinstance(raw, dict) else set()
    return entrypoints


def validate_dataset(cases: list[RoutingCase], *, root: Path = ROOT) -> list[CheckResult]:
    results: list[CheckResult] = []
    seen_ids: set[str] = set()
    by_skill: dict[str, list[RoutingCase]] = {skill: [] for skill in EXPECTED_SKILLS}
    entrypoints = load_declared_entrypoints(root)

    for case in cases:
        if case.id in seen_ids:
            results.append(CheckResult(case.id, "fail", "duplicate case id"))
        seen_ids.add(case.id)
        if case.expected_skill not in EXPECTED_SKILLS:
            results.append(CheckResult(case.id, "fail", "unknown expected_skill", {"expected_skill": case.expected_skill}))
            continue
        by_skill[case.expected_skill].append(case)
        if case.expected_entrypoint not in entrypoints.get(case.expected_skill, set()):
            results.append(
                CheckResult(
                    case.id,
                    "fail",
                    "expected_entrypoint is not declared by skill manifest",
                    {"skill": case.expected_skill, "entrypoint": case.expected_entrypoint},
                )
            )
        if not case.expected_artifact_types:
            results.append(CheckResult(case.id, "fail", "expected_artifact_types must not be empty"))
        if case.expected_entrypoint in LIVE_ENTRYPOINTS and not case.allow_live_refresh:
            results.append(CheckResult(case.id, "fail", "live entrypoint requires allow_live_refresh=true"))
        if case.expected_entrypoint not in LIVE_ENTRYPOINTS and case.allow_live_refresh:
            results.append(CheckResult(case.id, "fail", "allow_live_refresh=true requires live-capable entrypoint"))

    for skill, skill_cases in by_skill.items():
        count = len(skill_cases)
        if count < 5 or count > 10:
            results.append(CheckResult(skill, "fail", "skill case count must be 5..10", {"count": count}))
            continue
        tags = {tag for case in skill_cases for tag in case.tags}
        missing_tags = sorted(REQUIRED_TAGS_PER_SKILL - tags)
        if missing_tags:
            results.append(CheckResult(skill, "fail", "skill cases miss required coverage tags", {"missing_tags": ",".join(missing_tags)}))
        else:
            results.append(CheckResult(skill, "pass", "skill case coverage is complete", {"count": count}))

    if not results:
        results.append(CheckResult("_dataset", "pass", "dataset schema is valid"))
    return results


def evaluate_cases(cases: list[RoutingCase]) -> list[CheckResult]:
    results: list[CheckResult] = []
    for case in cases:
        decision = route_question(case.question)
        expected = RouteDecision(
            case.expected_skill,
            case.expected_entrypoint,
            period=case.expected_period,
            task_month=case.expected_task_month,
            allow_live_refresh=case.allow_live_refresh,
            artifact_types=case.expected_artifact_types,
        )
        mismatches: list[str] = []
        for field_name in ("skill", "entrypoint", "period", "task_month", "allow_live_refresh"):
            if getattr(decision, field_name) != getattr(expected, field_name):
                mismatches.append(f"{field_name}: expected {getattr(expected, field_name)!r}, got {getattr(decision, field_name)!r}")
        if set(decision.artifact_types) != set(expected.artifact_types):
            mismatches.append(f"artifact_types: expected {sorted(expected.artifact_types)!r}, got {sorted(decision.artifact_types)!r}")
        if not case.allow_live_refresh and decision.entrypoint in LIVE_ENTRYPOINTS:
            mismatches.append(f"ordinary case routed to live entrypoint {decision.entrypoint!r}")

        if mismatches:
            results.append(CheckResult(case.id, "fail", "; ".join(mismatches), {"question": case.question}))
        else:
            results.append(CheckResult(case.id, "pass", "routing decision matches expected", {"skill": decision.skill, "entrypoint": decision.entrypoint}))
    return results


def validate_assistant_contract(path: Path = DEFAULT_ASSISTANT_SKILL) -> list[CheckResult]:
    text = path.read_text(encoding="utf-8")
    required_markers = [
        "near-expiry-policy",
        "严禁调用 `refresh`",
        "zl-warning-task",
        "confirm",
        "kh-expiry-assessment",
        "yb-medical-policy",
        "refresh",
        "ps-delivery-report",
        "fetch_sources",
    ]
    missing = [marker for marker in required_markers if marker not in text]
    if missing:
        return [CheckResult("_assistant_contract", "fail", "baixingle-assistant route contract markers are missing", {"missing": ",".join(missing)})]
    return [CheckResult("_assistant_contract", "pass", "baixingle-assistant route contract markers are present")]


def collect_results(cases_path: Path = DEFAULT_CASES, *, root: Path = ROOT) -> list[CheckResult]:
    cases = load_cases(cases_path)
    results: list[CheckResult] = []
    results.extend(validate_dataset(cases, root=root))
    results.extend(validate_assistant_contract(root / "skills" / "baixingle-assistant" / "SKILL.md"))
    results.extend(evaluate_cases(cases))
    return results


def _print_human(results: list[CheckResult]) -> None:
    for item in results:
        prefix = {"pass": "PASS", "fail": "FAIL"}[item.status]
        print(f"[{prefix}] {item.case_id} - {item.message}")
        if item.metrics:
            print(f"        metrics: {json.dumps(item.metrics, ensure_ascii=False)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate Baixingle skill routing cases.")
    parser.add_argument("--root", default=str(ROOT), help="VangoAgent repository root.")
    parser.add_argument("--cases", default=str(DEFAULT_CASES), help="JSONL routing case file.")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    results = collect_results(Path(args.cases), root=root)
    if args.json:
        print(json.dumps([asdict(item) for item in results], ensure_ascii=False, indent=2))
    else:
        _print_human(results)
    return 1 if any(item.status == "fail" for item in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
