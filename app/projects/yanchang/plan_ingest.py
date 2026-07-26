"""运输计划入表（能力②）：LLM 抽取（理解/抽取）→ 确定性归一+入库（规则执行）。

守方案边界：模型只把"一条多行计划文本"抽成结构化 JSON；矿名/煤种归一、单位换算、版本覆盖、写库
全是确定性代码，不靠模型自由发挥。计划入库按 (日期/月+源+煤种+目的) 维护最新有效版本，避免重复计数。
"""
from __future__ import annotations

import asyncio
import json
import re
import uuid

from vango_harness.messages import Message, Role
from vango_harness.models.base import ModelRequest

# 发货源别名 → 标准矿名（简称/坑口归一）
MINE_ALIAS = {
    "可盖": "可可盖煤矿", "可可盖": "可可盖煤矿",
    "巴拉素": "巴拉素煤矿", "魏墙": "魏墙煤矿", "西湾": "西湾煤矿",
    "永乐": "永乐煤矿", "三江": "三江能源", "大梁湾": "大梁湾煤矿", "常乐堡": "常乐堡矿业",
}

_EXTRACT_PROMPT = (
    "你是物流计划抽取器。今天是 {today}。把下面这条运输计划文本抽成 JSON（只输出 JSON，不要多余文字）：\n"
    '{{"plan_type":"MONTHLY|DAILY|DAILY_ADJUST","plan_type_raw":"标题原文",'
    '"plan_date":"YYYY-MM-DD 或 null（把\'明日\'按今天+1、\'今日\'按今天解析；月度可 null）",'
    '"plan_month":"YYYY-MM 或 null（月度计划填）",'
    '"lines":[{{"source":"发货矿/源","coal":"煤种","dest":"目的地/到货厂/站台","quantity_ton":数字吨,"raw_line":"该行原句"}}]}}\n'
    "规则：①plan_type 看标题——含'调整/变更/补充/追加/更正/重报'→DAILY_ADJUST；含'月'→MONTHLY；含'明日/今日/某日'→DAILY。"
    "②每行形如'[源+煤种] 至 [目的地] [数量]吨'，源与煤种连写要拆开（如'巴拉素混煤'→source=巴拉素,coal=混煤；'可盖精煤'→source=可盖,coal=精煤）。"
    "③数量统一换算为吨数字（'2万吨'→20000）。\n\n计划文本：\n{text}"
)


def _strip_json(s: str) -> str:
    s = s.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\n?|\n?```$", "", s).strip()
    return s


async def extract_plan(text: str, model, today: str) -> dict:
    """调文本模型把计划文本抽成结构化 dict。失败抛异常由调用方兜。"""
    prompt = _EXTRACT_PROMPT.format(today=today, text=text)
    resp = await model.complete(ModelRequest(messages=[Message(role=Role.USER, content=prompt)]))
    return json.loads(_strip_json(resp.message.content or "{}"))


def _norm_qty(v) -> float | None:
    if isinstance(v, (int, float)):
        return float(v)
    if not v:
        return None
    s = str(v).replace(",", "")
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)", s)
    if not m:
        return None
    n = float(m.group(1))
    if "万" in s:
        n *= 1e4
    return n


def to_rows(parsed: dict, reporter: str, report_time: str, batch_id: str | None = None) -> list[dict]:
    """LLM 抽取结果 → 可入库行（确定性归一）。"""
    batch_id = batch_id or uuid.uuid4().hex[:16]
    ptype = (parsed.get("plan_type") or "DAILY").upper()
    if ptype not in ("MONTHLY", "DAILY", "DAILY_ADJUST"):
        ptype = "DAILY"
    rows = []
    for i, ln in enumerate(parsed.get("lines") or [], 1):
        src_raw = (ln.get("source") or "").strip()
        rows.append({
            "plan_batch_id": batch_id,
            "plan_type": ptype,
            "plan_type_raw": parsed.get("plan_type_raw"),
            "plan_date": parsed.get("plan_date") or None,
            "plan_month": parsed.get("plan_month") or None,
            "coal_type": (ln.get("coal") or "").strip() or None,
            "coal_type_raw": ln.get("coal"),
            "source_name": MINE_ALIAS.get(src_raw, src_raw) or None,
            "source_raw": src_raw or None,
            "dest_name": (ln.get("dest") or "").strip() or None,
            "dest_raw": ln.get("dest"),
            "quantity_ton": _norm_qty(ln.get("quantity_ton")),
            "quantity_raw": str(ln.get("quantity_ton")),
            "line_index": i,
            "raw_line": ln.get("raw_line"),
            "raw_text": parsed.get("_raw_text"),
            "reporter": reporter,
            "report_time": report_time,
        })
    return rows


def _version_key(r: dict) -> tuple | None:
    scope = None
    if r.get("plan_date"):
        scope = ("day", r["plan_date"])
    elif r.get("plan_month"):
        scope = ("month", r["plan_month"])
    if scope is None:
        return None
    return (scope, r.get("source_name") or "", r.get("coal_type") or "", r.get("dest_name") or "")


def dedupe_version_rows(rows: list[dict]) -> list[dict]:
    """同一次上报里同业务键重复时保留最后一条，避免同批次内自相覆盖后计数不一致。"""
    deduped: list[dict] = []
    pos_by_key: dict[tuple, int] = {}
    for r in rows:
        key = _version_key(r)
        if key is None:
            deduped.append(r)
            continue
        if key in pos_by_key:
            deduped[pos_by_key[key]] = r
        else:
            pos_by_key[key] = len(deduped)
            deduped.append(r)
    return deduped


_SUPERSEDE_DAY_SQL = (
    "update transport_plan set is_latest=false, status='SUPERSEDED' "
    "where project=%s and tenant_id=%s and is_latest and status='ACTIVE' and plan_date=%s "
    "and coalesce(source_name,'')=%s and coalesce(coal_type,'')=%s and coalesce(dest_name,'')=%s"
)

_SUPERSEDE_MONTH_SQL = (
    "update transport_plan set is_latest=false, status='SUPERSEDED' "
    "where project=%s and tenant_id=%s and is_latest and status='ACTIVE' and plan_month=%s "
    "and coalesce(source_name,'')=%s and coalesce(coal_type,'')=%s and coalesce(dest_name,'')=%s"
)


def ingest_rows(db, rows: list[dict], tenant: str = "yanchang", project: str = "yanchang") -> None:
    """覆盖旧版 + 插新版，同一事务原子提交；统计只认最新 ACTIVE 行。"""
    ops: list[tuple[str, list]] = []
    for r in dedupe_version_rows(rows):
        if r.get("plan_date"):
            ops.append((_SUPERSEDE_DAY_SQL, [project, tenant, r["plan_date"],
                                             r["source_name"] or "", r["coal_type"] or "", r["dest_name"] or ""]))
        elif r.get("plan_month"):
            ops.append((_SUPERSEDE_MONTH_SQL, [project, tenant, r["plan_month"],
                                               r["source_name"] or "", r["coal_type"] or "", r["dest_name"] or ""]))
        cols = ["tenant_id", "project", *r.keys()]
        vals = [tenant, project, *r.values()]
        ph = ",".join(["%s"] * len(cols))
        ops.append((f"insert into transport_plan({','.join(cols)}) values({ph})", vals))
    db.execute_txn(ops)


def _preview(draft: dict) -> dict:
    return {
        "plan_type": draft.get("plan_type"),
        "plan_date": draft.get("plan_date"),
        "plan_month": draft.get("plan_month"),
        "count": draft.get("count"),
        "rows": draft.get("rows") or [],
    }


async def parse_plan_draft(text: str, model, reporter: str, now: str) -> dict | None:
    """LLM 抽取 + 确定性归一，生成待审批草稿；不写业务库。"""
    parsed = await extract_plan(text, model, now[:10])
    parsed["_raw_text"] = text
    rows = dedupe_version_rows(to_rows(parsed, reporter=reporter, report_time=now))
    if not rows:
        return None
    preview_rows = [
        {
            "source_name": r["source_name"],
            "coal_type": r["coal_type"],
            "dest_name": r["dest_name"],
            "quantity_ton": r["quantity_ton"],
        }
        for r in rows
    ]
    return {
        "plan_type": parsed.get("plan_type"),
        "plan_date": parsed.get("plan_date"),
        "plan_month": parsed.get("plan_month"),
        "count": len(rows),
        "rows": preview_rows,
        "ingest_rows": rows,
        "raw_text": text,
        "reporter": reporter,
        "report_time": now,
    }


def commit_plan_draft(db, draft: dict, tenant: str = "yanchang", project: str = "yanchang") -> dict:
    """审批通过后写库，返回前端制式计划单数据。"""
    rows = draft.get("ingest_rows") or []
    ingest_rows(db, rows, tenant, project)
    return _preview(draft)


async def parse_and_ingest(text: str, model, db, reporter: str, now: str,
                           tenant: str = "yanchang") -> dict | None:
    """报计划全流程：LLM 抽取 → 确定性归一 → 原子入库。返回计划单数据(给 UI 渲染)；解析不出返回 None。"""
    draft = await parse_plan_draft(text, model, reporter, now)
    if not draft:
        return None
    return await asyncio.to_thread(commit_plan_draft, db, draft, tenant)
