"""notice_stats 工具：标讯问数 = 受限 DSL → 确定性编译只读 SQL（PG/biaonew）。

蓝图 §5.1 语义层中介：LLM 只填结构化参数（指标固定 count、维度/过滤白名单枚举），
工具内确定性编译为参数化只读 SQL，LLM 绝不裸写 SQL。要带到华晋/延长的核心模式。
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, field_validator

from vango_harness.context import RunContext
from vango_harness.messages import ToolResult
from app.projects.biao.notice_db import INDUSTRY, NoticeDB, check_date, esc_like
from app.projects.biao.rls import RLS_DENIED, resolve_region_filter

_GroupDim = Literal["type_name", "source_site", "region_name", "industry", "day", "month"]


class NoticeStatsArgs(BaseModel):
    """notice_stats 入参契约：loop 在调用前校验，填错字段会拿到精确报错而非静默吞掉。"""
    model_config = {"extra": "forbid"}  # 禁止臆造字段，迫使模型用白名单参数
    group_by: list[_GroupDim] | None = None
    region: str | None = None
    type_name: str | None = None
    source_site: str | None = None
    industry_code: str | None = None
    keyword: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    order: Literal["count_desc", "count_asc", "key"] | None = None
    limit: int | None = None

    @field_validator("date_from", "date_to")
    @classmethod
    def _check_dates(cls, v):
        return check_date(v)

# 维度白名单：DSL 维度 → PG 分组表达式（绝不接受外部原始标识符）
GROUP_EXPR = {
    "type_name": "coalesce(nullif(type_name,''),'(未知类型)')",
    "source_site": "source_site",
    "region_name": "coalesce(nullif(region_name,''),'(未知地区)')",
    "industry": "coalesce(nullif(industry_type_code,''),'(未分类)')",
    "day": "to_char(publish_date,'YYYY-MM-DD')",
    "month": "to_char(publish_date,'YYYY-MM')",
}
MAX_LIMIT = 200


class NoticeStatsTool:
    name = "notice_stats"
    args_model = NoticeStatsArgs   # loop 据此做入参校验（P0）
    description = (
        "对招投标标讯库做数量统计（count）。可按 公告类型(type_name)、来源平台(source_site)、"
        "地区(region_name)、行业(industry)、日(day)、月(month) 分组，可按地区/类型/平台/行业/关键词/发布日期范围过滤。"
        "数据覆盖发布日期约 2025-10 至 2026-06。用于回答'多少条/排名/各X分布/趋势'类问题。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "group_by": {
                "type": "array",
                "items": {"type": "string", "enum": list(GROUP_EXPR.keys())},
                "description": "分组维度，0-2 个；不分组则返回总数",
            },
            "region": {"type": "string", "description": "地区名包含筛选，如 新疆、北京"},
            "type_name": {"type": "string", "description": "公告类型包含筛选，如 招标公告、采购公告、中标公告"},
            "source_site": {"type": "string", "description": "来源平台编码精确筛选"},
            "industry_code": {"type": "string", "description": "行业大类编码 A-T"},
            "keyword": {"type": "string", "description": "标题关键词包含"},
            "date_from": {"type": "string", "description": "起始发布日期 YYYY-MM-DD"},
            "date_to": {"type": "string", "description": "截止发布日期 YYYY-MM-DD"},
            "order": {"type": "string", "enum": ["count_desc", "count_asc", "key"], "description": "默认 count_desc"},
            "limit": {"type": "integer", "description": "返回行数，默认 50（分组）"},
        },
    }

    def __init__(self, db: NoticeDB):
        self.db = db

    def _compile(self, a: dict) -> tuple[str, list]:
        params: list = []
        groups = [g for g in (a.get("group_by") or []) if g in GROUP_EXPR][:2]
        select_parts = [f"{GROUP_EXPR[g]} as g{i}" for i, g in enumerate(groups)]
        select_parts.append("count(*) as cnt")

        where = []
        if a.get("region"):
            where.append("region_name ilike %s escape '\\'"); params.append(f"%{esc_like(a['region'])}%")
        if a.get("type_name"):
            where.append("type_name ilike %s escape '\\'"); params.append(f"%{esc_like(a['type_name'])}%")
        if a.get("source_site"):
            where.append("source_site = %s"); params.append(a["source_site"])
        if a.get("industry_code"):
            where.append("industry_type_code = %s"); params.append(a["industry_code"].upper())
        if a.get("keyword"):
            where.append("title ilike %s escape '\\'"); params.append(f"%{esc_like(a['keyword'])}%")
        if a.get("date_from"):
            where.append("publish_date::date >= %s"); params.append(a["date_from"])
        if a.get("date_to"):
            where.append("publish_date::date <= %s"); params.append(a["date_to"])

        sql = f"select {', '.join(select_parts)} from notices"
        if where:
            sql += " where " + " and ".join(where)
        if groups:
            sql += " group by " + ", ".join(str(i + 1) for i in range(len(groups)))
            order = a.get("order", "count_desc")
            sql += " order by " + ("cnt asc" if order == "count_asc" else "1" if order == "key" else "cnt desc")
        default_limit = 50 if groups else 1
        limit = min(int(a.get("limit") or default_limit), MAX_LIMIT)
        sql += f" limit {limit}"
        return sql, params

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        region, allowed = resolve_region_filter(ctx)  # RLS：身份数据域强制，fail-closed，模型不可绕过
        if not allowed:
            return ToolResult(tool_call_id="", content=RLS_DENIED, is_error=True, meta={"rls_denied": True})
        if region:
            args = {**args, "region": region}
        try:
            sql, params = self._compile(args)
            rows = self.db.query(sql, params)
        except Exception as e:
            return ToolResult(tool_call_id="", content=f"查询失败：{e}", is_error=True, meta={"sql": locals().get("sql")})

        groups = [g for g in (args.get("group_by") or []) if g in GROUP_EXPR][:2]
        if not groups:
            total = rows[0][-1] if rows else 0
            content = f"共 {total} 条标讯（符合筛选条件）。"
        else:
            lines = []
            for r in rows:
                keys = list(r[:-1]); cnt = r[-1]
                if "industry" in groups:
                    i = groups.index("industry")
                    keys[i] = f"{keys[i]} {INDUSTRY.get(keys[i], '')}".strip()
                lines.append(f"  {' / '.join(str(k) for k in keys)}: {cnt}")
            cap = min(int(args.get("limit") or 50), MAX_LIMIT)
            head = (f"按 {'、'.join(groups)} 统计（返回前 {len(rows)} 组，可能不止——可缩小范围或调高 limit）："
                    if len(rows) >= cap else f"按 {'、'.join(groups)} 统计（共 {len(rows)} 组）：")
            content = head + "\n" + "\n".join(lines)
        return ToolResult(tool_call_id="", content=content,
                          meta={"sql": sql, "params": params, "rows": rows, "intent": "ask_data"})
