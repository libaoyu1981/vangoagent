"""notice_report 工具：标讯市场简报（报表，第三类能力）。

蓝图 §5.3：报表 = workflow（自主性≈0）。模板固定、数据源固定，确定性汇聚多源查询
成稿（Markdown），LLM 只做呈现。数据缺项降级标注，不阻断。生成的查询进 meta 作溯源。
RLS：身份数据域强制地区过滤。
"""
from __future__ import annotations

from pydantic import BaseModel, field_validator

from vango_harness.context import RunContext
from vango_harness.messages import ToolResult
from app.projects.biao.notice_db import INDUSTRY, NoticeDB, check_date, esc_like
from app.projects.biao.rls import RLS_DENIED, resolve_region_filter


class NoticeReportArgs(BaseModel):
    """notice_report 入参契约。"""
    model_config = {"extra": "forbid"}
    date_from: str | None = None
    date_to: str | None = None
    region: str | None = None
    industry_code: str | None = None
    keyword: str | None = None
    top_n: int | None = None

    @field_validator("date_from", "date_to")
    @classmethod
    def _check_dates(cls, v):
        return check_date(v)


class NoticeReportTool:
    name = "notice_report"
    args_model = NoticeReportArgs
    description = (
        "生成招投标市场简报/汇总报告。按 时间范围/地区/行业/关键词 汇总：标讯总量、"
        "公告类型分布、地区分布、行业分布、月度趋势，并列出范围内最新的重点标讯（项目、采购单位、预算）。"
        "用于'出一份简报/汇总报告/市场月报/某地区某行业概况'类需求。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "date_from": {"type": "string", "description": "起始发布日期 YYYY-MM-DD"},
            "date_to": {"type": "string", "description": "截止发布日期 YYYY-MM-DD"},
            "region": {"type": "string", "description": "地区名包含筛选，如 陕西、新疆"},
            "industry_code": {"type": "string", "description": "行业大类编码 A-T"},
            "keyword": {"type": "string", "description": "标题关键词包含"},
            "top_n": {"type": "integer", "description": "重点标讯条数，默认 8"},
        },
    }

    def __init__(self, db: NoticeDB):
        self.db = db

    def _where(self, a: dict, prefix: str = "") -> tuple[str, list]:
        where, params = [], []
        p = prefix
        if a.get("region"):
            where.append(f"{p}region_name ilike %s escape '\\'"); params.append(f"%{esc_like(a['region'])}%")
        if a.get("industry_code"):
            where.append(f"{p}industry_type_code = %s"); params.append(a["industry_code"].upper())
        if a.get("keyword"):
            where.append(f"{p}title ilike %s escape '\\'"); params.append(f"%{esc_like(a['keyword'])}%")
        if a.get("date_from"):
            where.append(f"{p}publish_date::date >= %s"); params.append(a["date_from"])
        if a.get("date_to"):
            where.append(f"{p}publish_date::date <= %s"); params.append(a["date_to"])
        return (" and ".join(where), params)

    @staticmethod
    def _dist(rows, mapper=None) -> str:
        if not rows:
            return "（无）"
        return "；".join(f"{(mapper(k) if mapper else k)}: {c}" for k, c in rows)

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        region, allowed = resolve_region_filter(ctx)  # RLS：fail-closed
        if not allowed:
            return ToolResult(tool_call_id="", content=RLS_DENIED, is_error=True, meta={"rls_denied": True})
        if region:
            args = {**args, "region": region}
        top_n = min(int(args.get("top_n") or 8), 30)
        clause, params = self._where(args)
        w = (" where " + clause) if clause else ""

        try:
            total = self.db.query(f"select count(*) from notices{w}", params)[0][0]
            by_type = self.db.query(
                f"select coalesce(nullif(type_name,''),'(未知)'), count(*) from notices{w} group by 1 order by 2 desc limit 6", params)
            by_region = self.db.query(
                f"select coalesce(nullif(region_name,''),'(未知)'), count(*) from notices{w} group by 1 order by 2 desc limit 6", params)
            by_industry = self.db.query(
                f"select coalesce(nullif(industry_type_code,''),'(未分类)'), count(*) from notices{w} group by 1 order by 2 desc limit 6", params)
            by_month = self.db.query(
                f"select to_char(publish_date,'YYYY-MM'), count(*) from notices{w} group by 1 order by 1", params)
            tclause, tparams = self._where(args, prefix="n.")
            tw = (" where " + tclause) if tclause else ""
            top = self.db.query(
                f"""select n.title, n.region_name, to_char(n.publish_date,'YYYY-MM-DD'), n.detail_url,
                           s.project_name, s.buyer, s.budget
                    from notices n
                    left join notice_summaries s on n.notice_id=s.notice_id and n.source_site=s.source_site
                    {tw}
                    order by n.publish_date desc nulls last limit {top_n}""", tparams)
        except Exception as e:
            return ToolResult(tool_call_id="", content=f"报表生成失败：{e}", is_error=True)

        # 范围描述
        rng = []
        if args.get("date_from") or args.get("date_to"):
            rng.append(f"{args.get('date_from','起')} ~ {args.get('date_to','今')}")
        if args.get("region"):
            rng.append(f"地区:{args['region']}")
        if args.get("industry_code"):
            code = args["industry_code"].upper()
            rng.append(f"行业:{code} {INDUSTRY.get(code,'')}")
        if args.get("keyword"):
            rng.append(f"关键词:{args['keyword']}")
        scope_note = f"（数据域强制:{region}）" if region else ""

        ind_str = "；".join(f"{k}{INDUSTRY.get(k, '')}: {c}" for k, c in by_industry) if by_industry else "（无）"
        md = ["# 招投标市场简报", f"**范围**：{('、'.join(rng) or '全量')} {scope_note}", "", "## 一、概览",
              f"- 标讯总量：**{total}** 条",
              f"- 按公告类型：{self._dist(by_type)}",
              f"- 按地区 Top：{self._dist(by_region)}",
              f"- 按行业 Top：{ind_str}",
              f"- 按月趋势：{self._dist(by_month)}",
              "", f"## 二、重点标讯（最新 {len(top)} 条）"]
        for i, r in enumerate(top, 1):
            title, region, date, url, proj, buyer, budget = r
            line = f"{i}. **{title}**（{region or '—'}，{date or '—'}）"
            extra = []
            if buyer:
                extra.append(f"采购单位：{buyer}")
            if budget:
                extra.append(f"预算：{budget}")
            if extra:
                line += "　" + "　".join(extra)
            if url:
                line += f"　[原文]({url})"
            md.append(line)
        md += ["", "## 三、数据口径",
               "- 覆盖发布日期约 2025-10 至 2026-06，来源 biaonew 标讯库。",
               "- 预算为公告原文文本（元/万元口径不一，未做数值归一）；行业按 GB/T 4754 大类。",
               "- 重点标讯按发布时间倒序取最新；缺项以 — 标注。"]
        content = "\n".join(md)
        return ToolResult(tool_call_id="", content=content,
                          meta={"intent": "report", "total": total, "top_n": len(top)})
