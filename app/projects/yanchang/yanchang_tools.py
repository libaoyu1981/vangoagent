"""yanchang 问数工具：受控 DSL → 确定性参数化只读 SQL（PG/yanchang）。

完全复用 biao notice_stats 的范式：LLM 只填白名单参数（指标固定、维度/过滤白名单枚举），
工具内确定性编译参数化只读 SQL，LLM 绝不裸写 SQL。这正是 Move3"通用查询引擎"要抽象的东西，
yanchang 是把它从 biao 抽出复用的第二真实样本。隔离：按 ctx.project 过滤（tenant_id 列已留，多租户启用后叠加）。
"""
from __future__ import annotations

import re
import hashlib
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, field_validator

from vango_harness.context import RunContext
from vango_harness.messages import ToolResult
from vango_harness.models.registry import get_model
from vango_harness.tools.base import ToolMetadata
from app.projects.yanchang.plan_ingest import commit_plan_draft, parse_plan_draft
from app.projects.yanchang.yanchang_db import YanchangDB, check_date, esc_like

# ---------- 磅单问数 ----------
_WB_GROUP = {
    "material": "coalesce(nullif(material_name,''),'(未知煤种)')",
    "carrier": "coalesce(nullif(carrier,''),'(未知承运)')",
    "shipper": "coalesce(nullif(shipper,''),'(未知发货)')",
    "consignee": "coalesce(nullif(consignee,''),'(未知收货)')",
    "station": "coalesce(nullif(station_name,''),'(未知站点)')",
    "source_system": "coalesce(nullif(source_system,''),'(未知系统)')",
    "day": "to_char(gross_time,'YYYY-MM-DD')",
    "month": "to_char(gross_time,'YYYY-MM')",
}
_WB_METRIC = {"count": "count(*)", "net_sum": "round(coalesce(sum(net_weight_t),0),3)",
              "gross_sum": "round(coalesce(sum(gross_weight_t),0),3)"}
# 结果表语义列名（前端结果表表头，与 rows 位置对齐：先各分组维度、末列指标）
_WB_GROUP_LABEL = {
    "material": "煤种", "carrier": "承运商", "shipper": "发货方", "consignee": "收货方",
    "station": "站点", "source_system": "来源系统", "day": "日期", "month": "月份",
}
_WB_METRIC_LABEL = {"count": "车次", "net_sum": "净重吨位", "gross_sum": "毛重吨位"}
_MAX_LIMIT = 200


class WeighStatsArgs(BaseModel):
    model_config = {"extra": "forbid"}
    metric: Literal["count", "net_sum", "gross_sum"] | None = None
    group_by: list[Literal["material", "carrier", "shipper", "consignee", "station", "source_system", "day", "month"]] | None = None
    material: str | None = None
    carrier: str | None = None
    vehicle_no: str | None = None
    station: str | None = None
    source_system: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    order: Literal["count_desc", "count_asc", "key"] | None = None
    limit: int | None = None

    @field_validator("date_from", "date_to")
    @classmethod
    def _d(cls, v):
        return check_date(v)


class WeighStatsTool:
    name = "yc_weigh_stats"
    args_model = WeighStatsArgs
    description = (
        "对延长物流磅单库做数量/吨位统计。指标 metric：count(车次数)/net_sum(净重吨)/gross_sum(毛重吨)。"
        "可按 煤种(material)、承运商(carrier)、发货单位(shipper)、收货单位(consignee)、站点(station)、来源系统(source_system)、日(day)、月(month) 分组；"
        "可按 煤种/承运/车号/站点/来源系统/过磅日期范围 过滤。用于'拉了多少车/多少吨/各煤种各车队分布/趋势'类问数。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "metric": {"type": "string", "enum": list(_WB_METRIC), "description": "默认 count"},
            "group_by": {"type": "array", "items": {"type": "string", "enum": list(_WB_GROUP)}, "description": "0-2 个分组维度"},
            "material": {"type": "string", "description": "煤种包含筛选，如 混煤/精煤"},
            "carrier": {"type": "string", "description": "承运商包含"},
            "vehicle_no": {"type": "string", "description": "车号包含"},
            "station": {"type": "string", "description": "站点包含"},
            "source_system": {"type": "string", "description": "来源系统包含"},
            "date_from": {"type": "string", "description": "过磅起始日 YYYY-MM-DD"},
            "date_to": {"type": "string", "description": "过磅截止日 YYYY-MM-DD"},
            "order": {"type": "string", "enum": ["count_desc", "count_asc", "key"]},
            "limit": {"type": "integer"},
        },
    }

    def __init__(self, db: YanchangDB):
        self.db = db

    def _compile(self, a: dict, project: str) -> tuple[str, list]:
        params: list = []
        groups = [g for g in (a.get("group_by") or []) if g in _WB_GROUP][:2]
        metric = a.get("metric") or "count"
        select = [f"{_WB_GROUP[g]} as g{i}" for i, g in enumerate(groups)]
        select.append(f"{_WB_METRIC[metric]} as m")
        where = ["project = %s"]
        params.append(project)
        for col, key in (("material_name", "material"), ("carrier", "carrier"),
                         ("vehicle_no", "vehicle_no"), ("station_name", "station"),
                         ("source_system", "source_system")):
            if a.get(key):
                where.append(f"{col} ilike %s escape '\\'")
                params.append(f"%{esc_like(a[key])}%")
        if a.get("date_from"):
            where.append("gross_time::date >= %s")
            params.append(a["date_from"])
        if a.get("date_to"):
            where.append("gross_time::date <= %s")
            params.append(a["date_to"])
        sql = f"select {', '.join(select)} from weighbill where " + " and ".join(where)
        if groups:
            sql += " group by " + ", ".join(str(i + 1) for i in range(len(groups)))
            order = a.get("order", "count_desc")
            sql += " order by " + ("m asc" if order == "count_asc" else "1" if order == "key" else "m desc")
        limit = min(int(a.get("limit") or (50 if groups else 1)), _MAX_LIMIT)
        return sql + f" limit {limit}", params

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        try:
            sql, params = self._compile(args, ctx.project)
            rows = self.db.query(sql, params)
        except Exception as e:
            return ToolResult(tool_call_id="", content=f"查询失败：{e}", is_error=True)
        metric = args.get("metric") or "count"
        unit = "车" if metric == "count" else "吨"
        groups = [g for g in (args.get("group_by") or []) if g in _WB_GROUP][:2]
        cols = [_WB_GROUP_LABEL[g] for g in groups] + [_WB_METRIC_LABEL[metric]]
        if not groups:
            v = rows[0][-1] if rows else 0
            content = f"合计 {v} {unit}（{'车次' if metric=='count' else metric}，符合筛选条件）。"
        else:
            lines = [f"  {' / '.join(str(k) for k in r[:-1])}: {r[-1]} {unit}" for r in rows]
            content = f"按 {'、'.join(groups)} 统计（{len(rows)} 组）：\n" + "\n".join(lines)
        return ToolResult(tool_call_id="", content=content, meta={"sql": sql, "params": params, "rows": rows, "columns": cols, "intent": "ask_data"})


# ---------- 计划问数 ----------
_PLAN_GROUP = {
    "coal_type": "coalesce(nullif(coal_type,''),'(未知煤种)')",
    "source": "coalesce(nullif(source_name,''),'(未知源)')",
    "dest": "coalesce(nullif(dest_name,''),'(未知目的)')",
    "plan_type": "plan_type",
    "day": "to_char(plan_date,'YYYY-MM-DD')",
    "month": "coalesce(plan_month, to_char(plan_date,'YYYY-MM'))",
}
_PLAN_METRIC = {"count": "count(*)", "qty_sum": "round(coalesce(sum(quantity_ton),0),2)"}
_PLAN_GROUP_LABEL = {
    "coal_type": "煤种", "source": "来源", "dest": "目的地", "plan_type": "计划类型",
    "day": "日期", "month": "月份",
}
_PLAN_METRIC_LABEL = {"count": "计划数", "qty_sum": "计划吨位"}


class PlanStatsArgs(BaseModel):
    model_config = {"extra": "forbid"}
    metric: Literal["count", "qty_sum"] | None = None
    group_by: list[Literal["coal_type", "source", "dest", "plan_type", "day", "month"]] | None = None
    coal_type: str | None = None
    source: str | None = None
    dest: str | None = None
    plan_type: Literal["MONTHLY", "DAILY", "DAILY_ADJUST"] | None = None
    date_from: str | None = None
    date_to: str | None = None
    order: Literal["count_desc", "count_asc", "key"] | None = None
    limit: int | None = None

    @field_validator("date_from", "date_to")
    @classmethod
    def _d(cls, v):
        return check_date(v)


class PlanStatsTool:
    name = "yc_plan_stats"
    args_model = PlanStatsArgs
    description = (
        "对延长物流运输计划做统计（默认只统计最新有效版本）。指标 metric：count(计划条目)/qty_sum(计划量吨)。"
        "可按 煤种(coal_type)、发货源(source)、目的站点(dest)、计划类型(plan_type)、日(day)、月(month) 分组；"
        "可按 煤种/源/目的/计划类型(月度MONTHLY/每日DAILY/每日调整DAILY_ADJUST)/计划日期范围 过滤。用于'计划了多少吨/各煤种各去向计划分布'类问数。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "metric": {"type": "string", "enum": list(_PLAN_METRIC), "description": "默认 count"},
            "group_by": {"type": "array", "items": {"type": "string", "enum": list(_PLAN_GROUP)}, "description": "0-2 个分组维度"},
            "coal_type": {"type": "string"}, "source": {"type": "string"}, "dest": {"type": "string"},
            "plan_type": {"type": "string", "enum": ["MONTHLY", "DAILY", "DAILY_ADJUST"]},
            "date_from": {"type": "string", "description": "计划起始日 YYYY-MM-DD"},
            "date_to": {"type": "string", "description": "计划截止日 YYYY-MM-DD"},
            "order": {"type": "string", "enum": ["count_desc", "count_asc", "key"]},
            "limit": {"type": "integer"},
        },
    }

    def __init__(self, db: YanchangDB):
        self.db = db

    def _compile(self, a: dict, project: str) -> tuple[str, list]:
        params: list = []
        groups = [g for g in (a.get("group_by") or []) if g in _PLAN_GROUP][:2]
        metric = a.get("metric") or "count"
        select = [f"{_PLAN_GROUP[g]} as g{i}" for i, g in enumerate(groups)]
        select.append(f"{_PLAN_METRIC[metric]} as m")
        where = ["project = %s", "is_latest = true", "status = 'ACTIVE'"]
        params.append(project)
        for col, key in (("coal_type", "coal_type"), ("source_name", "source"), ("dest_name", "dest")):
            if a.get(key):
                where.append(f"{col} ilike %s escape '\\'")
                params.append(f"%{esc_like(a[key])}%")
        if a.get("plan_type"):
            where.append("plan_type = %s")
            params.append(a["plan_type"])
        if a.get("date_from"):
            where.append("plan_date >= %s")
            params.append(a["date_from"])
        if a.get("date_to"):
            where.append("plan_date <= %s")
            params.append(a["date_to"])
        sql = f"select {', '.join(select)} from transport_plan where " + " and ".join(where)
        if groups:
            sql += " group by " + ", ".join(str(i + 1) for i in range(len(groups)))
            order = a.get("order", "count_desc")
            sql += " order by " + ("m asc" if order == "count_asc" else "1" if order == "key" else "m desc")
        limit = min(int(a.get("limit") or (50 if groups else 1)), _MAX_LIMIT)
        return sql + f" limit {limit}", params

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        try:
            sql, params = self._compile(args, ctx.project)
            rows = self.db.query(sql, params)
        except Exception as e:
            return ToolResult(tool_call_id="", content=f"查询失败：{e}", is_error=True)
        metric = args.get("metric") or "count"
        unit = "条" if metric == "count" else "吨"
        groups = [g for g in (args.get("group_by") or []) if g in _PLAN_GROUP][:2]
        cols = [_PLAN_GROUP_LABEL[g] for g in groups] + [_PLAN_METRIC_LABEL[metric]]
        if not groups:
            v = rows[0][-1] if rows else 0
            content = f"合计 {v} {unit}（最新有效计划，符合筛选条件）。"
        else:
            lines = [f"  {' / '.join(str(k) for k in r[:-1])}: {r[-1]} {unit}" for r in rows]
            content = f"按 {'、'.join(groups)} 统计（{len(rows)} 组，最新有效计划）：\n" + "\n".join(lines)
        return ToolResult(tool_call_id="", content=content, meta={"sql": sql, "params": params, "rows": rows, "columns": cols, "intent": "ask_data"})


# ---------- 报计划（登记运输计划，对话内完成）----------
_PLAN_TYPE_LABEL = {"MONTHLY": "月度计划", "DAILY": "每日计划", "DAILY_ADJUST": "每日调整"}
_PLAN_SUBMIT_RE = re.compile(r"(下达|登记|上报|录入|新增|发布|安排|提报|上站计划|运输计划|月度计划|每日计划|计划调整|调整|变更|补充|追加|更正|重报)")
_PLAN_QUERY_RE = re.compile(r"(多少|几|累计|统计|查询|问数|合计|总计|分布|执行|完成|计划量|按.+看)")
_PLAN_DETAIL_RE = re.compile(r"至[^，,。；;\n]{1,80}?([0-9]+(?:\.[0-9]+)?\s*万?\s*吨)")


def _compact_text(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _same_current_turn(text: str, current_message: str | None) -> bool:
    """yc_record_plan 只允许处理当前用户消息中的计划文本，避免历史计划被再次入库。"""
    if not current_message:
        return True
    a, b = _compact_text(text), _compact_text(current_message)
    return bool(a and b and (a in b or b in a))


def _looks_like_plan_submission(text: str) -> bool:
    """粗判是否为计划下达/登记文本；问数语句即便含"计划"也不能写库。"""
    s = _compact_text(text)
    has_submit = bool(_PLAN_SUBMIT_RE.search(s))
    has_detail = bool(_PLAN_DETAIL_RE.search(s))
    has_query = bool(_PLAN_QUERY_RE.search(s))
    if has_detail and has_submit:
        return True
    if has_query and not has_detail:
        return False
    return has_detail and ("计划" in s or "调整" in s or "变更" in s)


class RecordPlanArgs(BaseModel):
    model_config = {"extra": "forbid"}
    text: str


class RecordPlanTool:
    name = "yc_record_plan"
    args_model = RecordPlanArgs
    metadata = ToolMetadata(
        risk_level="high",
        data_domains=("yanchang.transport_plan",),
        side_effect="write",
        requires_approval=True,
        idempotency_key="sha256(tenant_id,project,normalized_text)",
        audit_level="high",
        sandbox_profile="high_risk_isolated",
        network_access="none",
    )
    description = (
        "登记/上报运输计划。仅当当前用户消息是在下达/登记/上报/调整运输计划时调用；"
        "当前消息是查询、统计、累计、问计划多少吨时禁止调用，应使用 yc_plan_stats。"
        "用户发来一段运输计划文本（如『明日上站计划：巴拉素混煤至华业开泰 20000吨，可盖精煤至孟家壕 6000吨』，"
        "或月度计划、每日计划、计划调整等）时，把整段原文原样传入 text。系统会自动解析成多行结构化计划并入库"
        "（同 日期/月+源+煤种+目的 的最新有效计划会覆盖旧版）。调用后系统已生成一张制式计划单展示给用户，"
        "你只需简洁回复『计划已下达』并报出条数与合计吨数即可，无需逐行罗列。"
    )
    parameters = {
        "type": "object",
        "properties": {"text": {"type": "string", "description": "运输计划原文（整段，含标题与各行明细）"}},
        "required": ["text"],
    }

    def __init__(self, db: YanchangDB, model_name: str):
        self.db = db
        self.model_name = model_name

    def _validate_text(self, args: dict, ctx: RunContext) -> tuple[str | None, ToolResult | None]:
        text = (args.get("text") or "").strip()
        if not text:
            return None, ToolResult(tool_call_id="", content="计划文本为空", is_error=True)
        current_message = ctx.state.get("current_message")
        if not _same_current_turn(text, current_message):
            return None, ToolResult(
                tool_call_id="",
                content="当前调用的计划文本不属于本轮用户消息，已拒绝入库；如需查询计划数据请使用 yc_plan_stats。",
                meta={"intent": "record_plan_rejected", "guarded": True},
            )
        if not _looks_like_plan_submission(text):
            return None, ToolResult(
                tool_call_id="",
                content="当前消息看起来是计划查询而不是计划下达，已拒绝入库；请使用 yc_plan_stats 查询计划数据。",
                meta={"intent": "record_plan_rejected", "guarded": True},
            )
        return text, None

    @staticmethod
    def _idempotency_key(ctx: RunContext, text: str) -> str:
        normalized = _compact_text(text)
        body = f"yc_record_plan|{ctx.tenant_id}|{ctx.project}|{normalized}"
        return hashlib.sha256(body.encode("utf-8")).hexdigest()

    async def prepare_approval(self, args: dict, ctx: RunContext) -> dict | None:
        text, err = self._validate_text(args, ctx)
        if err is not None:
            return {
                "idempotency_key": self._idempotency_key(ctx, args.get("text") or ""),
                "preview": {"_error": err.content},
                "message": err.content,
                "blocked": True,
            }
        assert text is not None
        reporter = (args.get("reporter") or "").strip() or getattr(getattr(ctx, "identity", None), "user_id", None) or "业务上报"
        now = datetime.now().isoformat(timespec="seconds")
        draft = await parse_plan_draft(text, get_model(self.model_name), reporter, now)
        if not draft:
            return None
        total = round(sum(r["quantity_ton"] or 0 for r in draft["rows"]), 2)
        plan_type = str(draft.get("plan_type") or "")
        label = _PLAN_TYPE_LABEL.get(plan_type, plan_type)
        date_part = f"（{draft['plan_date']}）" if draft.get("plan_date") else ""
        preview = {
            "plan_type": draft.get("plan_type"),
            "plan_date": draft.get("plan_date"),
            "plan_month": draft.get("plan_month"),
            "count": draft.get("count"),
            "rows": draft.get("rows"),
            "total_ton": total,
        }
        return {
            "idempotency_key": self._idempotency_key(ctx, text),
            "preview": preview,
            "plan_draft": draft,
            "message": f"已生成待审批{label}{date_part}，共 {draft['count']} 条、合计 {total} 吨；尚未入库。",
        }

    async def commit_approval(self, approval: dict, ctx: RunContext) -> ToolResult:
        draft = (approval.get("draft") or {}).get("plan_draft")
        approval_id = approval.get("approval_id")
        if not draft:
            return ToolResult(
                tool_call_id=approval.get("tool_call_id") or "",
                content="审批草稿缺失，无法下达计划。",
                is_error=True,
                meta={"intent": "record_plan_failed", "approval_id": approval_id},
            )
        try:
            res = commit_plan_draft(self.db, draft)
        except Exception as e:
            return ToolResult(
                tool_call_id=approval.get("tool_call_id") or "",
                content=f"计划入库失败：{type(e).__name__}",
                is_error=True,
                meta={"intent": "record_plan_failed", "approval_id": approval_id, "error_type": type(e).__name__},
            )
        total = round(sum(r["quantity_ton"] or 0 for r in res["rows"]), 2)
        plan_type = str(res.get("plan_type") or "")
        label = _PLAN_TYPE_LABEL.get(plan_type, plan_type)
        date_part = f"（{res['plan_date']}）" if res.get("plan_date") else ""
        content = f"已下达{label}{date_part}，共 {res['count']} 条、合计 {total} 吨，已入库。"
        return ToolResult(
            tool_call_id=approval.get("tool_call_id") or "",
            content=content,
            meta={**res, "intent": "record_plan", "approval_id": approval_id, "approval_status": "committed"},
        )

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        text, err = self._validate_text(args, ctx)
        if err is not None:
            return err
        return ToolResult(
            tool_call_id="",
            content="运输计划写入需要人工审批，当前未执行入库。",
            meta={
                "intent": "approval_required",
                "approval_required": True,
                "idempotency_key": self._idempotency_key(ctx, text or ""),
            },
        )
