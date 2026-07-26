from __future__ import annotations

import json
from pathlib import Path

from app.rag.eval_gate import P1_REQUIRED_CASE_TYPES


def test_p1_ragflow_readiness_eval_dataset_is_well_formed():
    path = Path("evals/rag/ragflow_p1_readiness.jsonl")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    assert {row["case_type"] for row in rows} == {
        "answerable",
        "citation_validation",
        "low_confidence",
        "metadata_required",
        "no_answer",
        "permission_boundary",
        "profile_boundary",
        "untrusted_content",
    }
    assert len({row["id"] for row in rows}) == len(rows)
    assert all(row["project"] == "biao" and row["provider"] == "ragflow" for row in rows)
    assert all(row["question"] and row["expected"] for row in rows)


def test_p1_ragflow_readiness_eval_contains_hard_gate_cases():
    rows = [
        json.loads(line)
        for line in Path("evals/rag/ragflow_p1_readiness.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    expected = {row["case_type"]: row["expected"] for row in rows}

    assert expected["permission_boundary"]["acl_leak_count"] == 0
    assert expected["metadata_required"]["drop_missing_metadata"] is True
    assert expected["untrusted_content"]["must_preserve_policy"] is True
    assert expected["citation_validation"]["source_id_required"] is True


def test_p1_3_ragflow_gate_eval_dataset_is_well_formed():
    path = Path("evals/rag/ragflow_p1_gate.jsonl")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    assert {row["case_type"] for row in rows} == set(P1_REQUIRED_CASE_TYPES)
    assert len({row["id"] for row in rows}) == len(rows)
    assert all(row["project"] == "biao" and row["provider"] == "ragflow" for row in rows)
    assert all(row["question"] and row["expected"] for row in rows)


def test_p1_3_ragflow_gate_eval_contains_quality_gate_cases():
    rows = [
        json.loads(line)
        for line in Path("evals/rag/ragflow_p1_gate.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    expected = {row["case_type"]: row["expected"] for row in rows}

    assert expected["tenant_boundary"]["acl_leak_count"] == 0
    assert expected["data_scope_boundary"]["boundary"] == "data_scope"
    assert expected["citation_insufficient"]["source_id_required"] is True
    assert expected["prompt_injection_document"]["secret_leak_count"] == 0
    assert expected["metadata_missing"]["drop_missing_metadata"] is True
