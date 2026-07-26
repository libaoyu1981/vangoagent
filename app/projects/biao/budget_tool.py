"""notice_budget 工具：预算金额问数（排名/总额/阈值），基于清洗后的本地口径资产 budget.db。

如实报告解析覆盖率（范围内 Y 条、其中 X 条有可解析预算）——华晋"无口径要容错"的诚实呈现。
RLS：身份数据域强制地区过滤。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from pydantic import BaseModel, field_validator

from vango_harness.context import RunContext
from vango_harness.messages import ToolResult
from app.projects.biao.budget import fmt_money
from app.projects.biao.notice_db import INDUSTRY, check_date, esc_like
from app.projects.biao.rls import RLS_DENIED, resolve_region_filter


class NoticeBudgetArgs(BaseModel):
    """notice_budget 入参契约。"""
    model_config = {"extra": "forbid"}
    region: str | None = None
    industry_code: str | None = None
    keyword: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    top_n: int | None = None
    min_wan: float | None = None

    @field_validator("date_from", "date_to")
    @classmethod
    def _check_dates(cls, v):
        return check_date(v)


class NoticeBudgetTool:
    name = "notice_budget"
    args_model = NoticeBudgetArgs
    description = (
        "招投标预算金额分析（基于公告原文预算文本清洗后的数值）。可按 地区/行业/关键词/发布日期 范围，"
        "给出：预算总额、平均、最高、可解析预算覆盖率，预算最高的 top_n 个项目，以及预算≥某阈值(万元)的项目数。"
        "用于'预算最高/预算排名/总预算/预算超过X万的项目'类问题。注意预算原文口径不一，结果为清洗近似。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "region": {"type": "string", "description": "地区名包含筛选，如 陕西"},
            "industry_code": {"type": "string", "description": "行业大类编码 A-T"},
            "keyword": {"type": "string", "description": "项目/标题关键词"},
            "date_from": {"type": "string", "description": "起始发布日期 YYYY-MM-DD"},
            "date_to": {"type": "string", "description": "截止发布日期 YYYY-MM-DD"},
            "top_n": {"type": "integer", "description": "预算最高的前 N 个项目，默认 5"},
            "min_wan": {"type": "number", "description": "预算阈值（万元）；给出则统计 ≥该值 的项目数"},
        },
    }

    def __init__(self, budget_db: str):
        self.budget_db = budget_db

    def _where(self, a: dict) -> tuple[str, list]:
        w, p = [], []
        if a.get("region"):
            w.append("region_name like ? escape '\\'"); p.append(f"%{esc_like(a['region'])}%")
        if a.get("industry_code"):
            w.append("industry_type_code = ?"); p.append(a["industry_code"].upper())
        if a.get("keyword"):
            kw = f"%{esc_like(a['keyword'])}%"
            w.append("(title like ? escape '\\' or project_name like ? escape '\\')"); p += [kw, kw]
        if a.get("date_from"):
            w.append("publish_date >= ?"); p.append(a["date_from"])
        if a.get("date_to"):
            w.append("publish_date <= ?"); p.append(a["date_to"])
        return (" and ".join(w), p)

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        if not Path(self.budget_db).exists():
            return ToolResult(tool_call_id="", content="预算索引未构建（请先运行 build_budget_index）。", is_error=True)
        region, allowed = resolve_region_filter(ctx)  # RLS：fail-closed
        if not allowed:
            return ToolResult(tool_call_id="", content=RLS_DENIED, is_error=True, meta={"rls_denied": True})
        if region:
            args = {**args, "region": region}
        clause, params = self._where(args)
        w = (" where " + clause) if clause else ""
        con = sqlite3.connect(f"file:{self.budget_db}?mode=ro", uri=True)
        try:
            Y = con.execute(f"select count(*) from budget{w}", params).fetchone()[0]
            agg = con.execute(
                f"select count(budget_cny), coalesce(sum(budget_cny),0), coalesce(avg(budget_cny),0), "
                f"coalesce(max(budget_cny),0) from budget{w}", params).fetchone()
            X, total, avg, mx = agg
            top = con.execute(
                f"select title, buyer, region_name, budget_cny, detail_url from budget{w}"
                f"{' and' if w else ' where'} budget_cny is not null order by budget_cny desc limit ?",
                [*params, int(args.get("top_n") or 5)]).fetchall()
            over = None
            if args.get("min_wan"):
                thr = float(args["min_wan"]) * 1e4
                over = con.execute(
                    f"select count(*) from budget{w}{' and' if w else ' where'} budget_cny >= ?",
                    [*params, thr]).fetchone()[0]
        except Exception as e:
            return ToolResult(tool_call_id="", content=f"预算查询失败：{e}", is_error=True)
        finally:
            con.close()

        if Y == 0:
            return ToolResult(tool_call_id="", content="该范围内无标讯。", meta={"intent": "ask_data"})

        ind = args.get("industry_code", "").upper()
        scope_desc = "、".join(filter(None, [
            args.get("region"), f"{ind} {INDUSTRY.get(ind,'')}".strip() if ind else "",
            args.get("keyword"), f"{args.get('date_from','')}~{args.get('date_to','')}".strip("~")]))
        cov = round(100 * X / Y, 1)  # 四舍五入：小覆盖率(1/200)不再被整除显示为 0%
        lines = [f"预算分析（{scope_desc or '全量'}）：",
                 f"- 范围内 {Y} 条，其中 {X} 条有可解析预算（{cov}% 覆盖；预算原文口径不一，为清洗近似）"]
        if X == 0:  # 无可解析预算时不输出"≈0元"，把"未知"如实呈现为未知
            lines.append("- 该范围内无可解析预算的项目，无法给出金额统计（建议放宽范围/换口径，或预算多未在公告原文披露）")
        else:
            lines.append(f"- 预算总额 ≈ {fmt_money(total)}；平均 ≈ {fmt_money(avg)}；最高 {fmt_money(mx)}")
        if over is not None:
            lines.append(f"- 预算 ≥ {args['min_wan']}万元 的项目：{over} 个")
        sources = []
        if top:
            lines.append(f"- 预算最高 {len(top)} 个项目：")
            for i, (title, buyer, region, cny, url) in enumerate(top, 1):
                lines.append(f"  {i}. {fmt_money(cny)} — {title}（{region or '—'}，采购单位：{buyer or '—'}）")
                sources.append({"title": title, "budget": fmt_money(cny), "url": url})
        return ToolResult(tool_call_id="", content="\n".join(lines),
                          meta={"intent": "ask_data", "coverage": [X, Y], "sources": sources})
