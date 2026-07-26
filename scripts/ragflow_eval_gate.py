from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.rag.eval_gate import (
    DEFAULT_EVAL_CASES_PATH,
    DEFAULT_EVAL_GATE_REPORT_PATH,
    DEFAULT_LIVE_EVAL_REPORT_PATH,
    run_eval_gate,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the P1-3 sanitized RAG eval quality gate.")
    parser.add_argument("--source-report", default=DEFAULT_LIVE_EVAL_REPORT_PATH)
    parser.add_argument("--cases", default=DEFAULT_EVAL_CASES_PATH)
    parser.add_argument("--output", default=DEFAULT_EVAL_GATE_REPORT_PATH)
    parser.add_argument("--knowledge-id", default="")
    args = parser.parse_args()

    report = run_eval_gate(
        source_report_path=args.source_report,
        cases_path=args.cases,
        output_path=args.output,
        knowledge_id=args.knowledge_id,
    )
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
