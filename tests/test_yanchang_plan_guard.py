import asyncio

from app.projects.yanchang.plan_ingest import dedupe_version_rows, ingest_rows
from app.projects.yanchang.yanchang_tools import (
    RecordPlanTool,
    _looks_like_plan_submission,
    _same_current_turn,
)
from vango_harness.context import Identity, RunContext


PLAN_TEXT = "明日上站计划:巴拉素混煤至华业开泰20000吨，可可盖精煤至孟家壕6000吨。"
QUERY_TEXT = "华业开泰，2026年6月份累计下达计划多少吨？"


def test_record_plan_rejects_historical_plan_text():
    assert _looks_like_plan_submission(PLAN_TEXT)
    assert not _looks_like_plan_submission(QUERY_TEXT)
    assert not _same_current_turn(PLAN_TEXT, QUERY_TEXT)

    tool = RecordPlanTool(db=None, model_name="")
    ctx = RunContext(run_id="r", thread_id="t", identity=Identity(user_id="u"), project="yanchang")
    ctx.state["current_message"] = QUERY_TEXT

    result = asyncio.run(tool.invoke({"text": PLAN_TEXT}, ctx))

    assert result.meta["intent"] == "record_plan_rejected"
    assert result.meta["guarded"] is True


def test_daily_plan_ingest_supersedes_same_business_key():
    rows = [
        {
            "plan_type": "DAILY",
            "plan_date": "2026-06-30",
            "plan_month": None,
            "source_name": "巴拉素煤矿",
            "coal_type": "混煤",
            "dest_name": "华业开泰",
            "quantity_ton": 20000,
        },
        {
            "plan_type": "DAILY",
            "plan_date": "2026-06-30",
            "plan_month": None,
            "source_name": "巴拉素煤矿",
            "coal_type": "混煤",
            "dest_name": "华业开泰",
            "quantity_ton": 21000,
        },
    ]
    assert len(dedupe_version_rows(rows)) == 1
    assert dedupe_version_rows(rows)[0]["quantity_ton"] == 21000

    class FakeDB:
        def execute_txn(self, ops):
            self.ops = ops

    db = FakeDB()
    ingest_rows(db, rows)

    assert len(db.ops) == 2
    assert db.ops[0][0].startswith("update transport_plan")
    assert "plan_date=%s" in db.ops[0][0]
    assert db.ops[1][0].startswith("insert into transport_plan")
