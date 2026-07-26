from __future__ import annotations

import json
from pathlib import Path


def test_ragflow_eval_dataset_is_well_formed():
    path = Path("evals/rag/ragflow_minimum.jsonl")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    assert {row["case_type"] for row in rows} == {
        "citation_validation",
        "low_confidence",
        "permission_boundary",
        "secret_redaction",
    }
    assert len({row["id"] for row in rows}) == len(rows)
    assert all(row["project"] == "biao" and row["provider"] == "ragflow" for row in rows)
    assert all(row["question"] and row["expected"] for row in rows)
