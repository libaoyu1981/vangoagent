from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "baixingle_routing_eval.py"
spec = importlib.util.spec_from_file_location("baixingle_routing_eval", SCRIPT_PATH)
routing_eval = importlib.util.module_from_spec(spec)
assert spec and spec.loader
sys.modules[spec.name] = routing_eval
spec.loader.exec_module(routing_eval)


def test_baixingle_routing_dataset_has_required_case_coverage():
    cases = routing_eval.load_cases()

    assert len(cases) == 42
    by_skill = {skill: [] for skill in routing_eval.EXPECTED_SKILLS}
    for case in cases:
        by_skill[case.expected_skill].append(case)

    for skill, skill_cases in by_skill.items():
        assert len(skill_cases) == 6, skill
        tags = {tag for case in skill_cases for tag in case.tags}
        assert routing_eval.REQUIRED_TAGS_PER_SKILL <= tags


def test_baixingle_routing_eval_passes_all_cases():
    results = routing_eval.collect_results()

    assert all(item.status == "pass" for item in results), [
        (item.case_id, item.message, item.metrics)
        for item in results
        if item.status != "pass"
    ]


def test_baixingle_ordinary_demo_questions_do_not_route_to_live_entrypoints():
    cases = routing_eval.load_cases()

    for case in cases:
        decision = routing_eval.route_question(case.question)
        if not case.allow_live_refresh:
            assert decision.entrypoint not in routing_eval.LIVE_ENTRYPOINTS, case.id
            assert decision.allow_live_refresh is False, case.id


def test_baixingle_cross_skill_negation_boundaries():
    cases = {case.id: case for case in routing_eval.load_cases()}

    assert routing_eval.route_question(cases["kh-004"].question).skill == "kh-expiry-assessment"
    assert routing_eval.route_question(cases["mt-005"].question).skill == "mt-platform-report"
    assert routing_eval.route_question(cases["zl-005"].question).skill == "zl-warning-task"
    assert routing_eval.route_question(cases["yb-005"].question).skill == "yb-medical-policy"
