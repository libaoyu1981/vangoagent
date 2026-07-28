from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, field_validator

from app.edition.build import PRODUCT_EDITION
from vango_harness.context import RunContext
from vango_harness.messages import ToolResult
from vango_harness.tools.base import ToolMetadata

from .db import YudaoMysqlDB, check_date, md_table, money, number


class _YudaoScopeError(Exception):
    """Private marker for fail-closed Workspace/Tenant scope rejection."""


_YUDAO_TENANT_RE = re.compile(r"[1-9][0-9]{0,18}")
_SIGNED_BIGINT_MAX = (1 << 63) - 1


def _require_yudao_tenant(
    ctx: RunContext,
    *,
    expected_project: str,
    expected_profile: str,
    require_workspace_binding: bool,
) -> int:
    """Resolve a canonical Tenant from the build-fixed runtime authority."""

    def exact_scope_text_matches(supplied: object, expected: object) -> bool:
        if type(supplied) is not str or type(expected) is not str:
            return False
        try:
            supplied_bytes = supplied.encode("utf-8", errors="strict")
            expected_bytes = expected.encode("utf-8", errors="strict")
        except UnicodeEncodeError:
            return False
        return supplied_bytes == expected_bytes

    try:
        if require_workspace_binding:
            scope = ctx.require_workspace_binding(stage="tool_gate")
        else:
            scope = ctx.optional_workspace_binding(stage="tool_gate")
        if scope is not None:
            if not exact_scope_text_matches(
                scope.project_id,
                expected_project,
            ) or not exact_scope_text_matches(
                scope.profile_key,
                expected_profile,
            ):
                raise _YudaoScopeError
            raw_tenant = scope.tenant_id
        else:
            if (
                not exact_scope_text_matches(ctx.project, expected_project)
                or ctx.tenant_id != ctx.tenant.tenant_id
                or any(
                    (
                        ctx.installation_scope_id,
                        ctx.workspace_id,
                        ctx.profile_key,
                        ctx.agent_instance_id,
                    )
                )
            ):
                raise _YudaoScopeError
            raw_tenant = ctx.tenant_id
        if (
            type(raw_tenant) is not str
            or _YUDAO_TENANT_RE.fullmatch(raw_tenant) is None
        ):
            raise _YudaoScopeError
        tenant_id = int(raw_tenant)
        if tenant_id > _SIGNED_BIGINT_MAX or str(tenant_id) != raw_tenant:
            raise _YudaoScopeError
        return tenant_id
    except _YudaoScopeError:
        raise
    except Exception as exc:
        raise _YudaoScopeError from exc


def _yudao_error(
    *,
    message: str,
    error_code: str,
    retryable: bool,
) -> ToolResult:
    return ToolResult(
        tool_call_id="",
        content=message,
        is_error=True,
        meta={"error_code": error_code, "retryable": retryable},
    )


def _preflight_yudao_arguments(
    args: dict,
    *,
    model_type: type[BaseModel],
    message: str,
) -> ToolResult | None:
    try:
        model_type.model_validate(args)
    except Exception:
        return _yudao_error(
            message=message,
            error_code="YUDAO_ARGUMENT_INVALID",
            retryable=False,
        )
    return None


def _validate_binding_mode(require_workspace_binding: bool) -> bool:
    if type(require_workspace_binding) is not bool:
        raise TypeError("require_workspace_binding must be a bool")
    if not require_workspace_binding and PRODUCT_EDITION != "enterprise":
        raise ValueError(
            "workspace-binding compatibility mode requires an enterprise build"
        )
    return require_workspace_binding


def _date_clause(col: str, date_from: str | None, date_to: str | None) -> tuple[str, list[str]]:
    parts: list[str] = []
    params: list[str] = []
    if date_from:
        parts.append(f"{col} >= %s")
        params.append(f"{date_from} 00:00:00")
    if date_to:
        parts.append(f"{col} <= %s")
        params.append(f"{date_to} 23:59:59")
    return (" and " + " and ".join(parts) if parts else ""), params


def _safe_limit(value: int | None, default: int = 10, max_value: int = 30) -> int:
    try:
        out = int(value or default)
    except Exception:
        out = default
    return max(1, min(out, max_value))


class _DateArgs(BaseModel):
    model_config = {"extra": "forbid"}
    date_from: str | None = None
    date_to: str | None = None
    limit: int | None = None

    @field_validator("date_from", "date_to")
    @classmethod
    def _date(cls, value):
        return check_date(value)


class CrmMarketingArgs(_DateArgs):
    scenario: Literal["funnel", "customer", "receivable", "followup"] | None = None


class CrmMarketingAnalyzeTool:
    name = "crm_marketing_analyze"
    metadata = ToolMetadata(
        risk_level="medium",
        data_domains=("yudao.crm", "yudao.crm.demo_seed"),
        side_effect="read",
        audit_level="standard",
        sandbox_profile="read_only",
    )
    description = (
        "客户营销 CRM 只读分析工具。scenario=funnel 做线索-客户-商机-合同-回款漏斗；"
        "customer 做客户行业/等级/来源分布和重点客户；receivable 做合同回款和月度现金回收；"
        "followup 做跟进活跃度、待跟进和超期待办。日期筛选按各业务表主日期字段应用。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "scenario": {"type": "string", "enum": ["funnel", "customer", "receivable", "followup"], "description": "默认 funnel"},
            "date_from": {"type": "string", "description": "起始日期 YYYY-MM-DD"},
            "date_to": {"type": "string", "description": "截止日期 YYYY-MM-DD"},
            "limit": {"type": "integer", "description": "明细/排名返回条数，默认 10，最多 30"},
        },
        "additionalProperties": False,
    }

    def __init__(
        self,
        db: YudaoMysqlDB,
        *,
        require_workspace_binding: bool = True,
    ):
        self.db = db
        self._require_workspace_binding = _validate_binding_mode(
            require_workspace_binding
        )

    @property
    def require_workspace_binding(self) -> bool:
        return self._require_workspace_binding

    def preflight_validate_arguments(self, args: dict) -> ToolResult | None:
        return _preflight_yudao_arguments(
            args,
            model_type=CrmMarketingArgs,
            message="CRM 分析请求参数无效。",
        )

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        try:
            tenant_id = _require_yudao_tenant(
                ctx,
                expected_project="crm",
                expected_profile="crm",
                require_workspace_binding=self._require_workspace_binding,
            )
        except _YudaoScopeError:
            return _yudao_error(
                message="CRM 分析不可用：工作空间绑定校验失败。",
                error_code="YUDAO_SCOPE_REJECTED",
                retryable=False,
            )
        try:
            a = CrmMarketingArgs.model_validate(args).model_dump()
        except Exception:
            return _yudao_error(
                message="CRM 分析请求参数无效。",
                error_code="YUDAO_ARGUMENT_INVALID",
                retryable=False,
            )
        try:
            scenario = a.get("scenario") or "funnel"
            if scenario == "customer":
                content, meta = self._customer(a, tenant_id)
            elif scenario == "receivable":
                content, meta = self._receivable(a, tenant_id)
            elif scenario == "followup":
                content, meta = self._followup(a, tenant_id)
            else:
                content, meta = self._funnel(a, tenant_id)
            return ToolResult(tool_call_id="", content=content, meta={"intent": "crm_marketing", **meta})
        except Exception:
            return _yudao_error(
                message="CRM 分析暂时不可用，请稍后重试。",
                error_code="YUDAO_QUERY_FAILED",
                retryable=True,
            )

    def _funnel(self, a: dict, tenant_id: int) -> tuple[str, dict]:
        lim = _safe_limit(a.get("limit"))
        c1, p1 = _date_clause("create_time", a.get("date_from"), a.get("date_to"))
        c2, p2 = _date_clause("order_date", a.get("date_from"), a.get("date_to"))
        c3, p3 = _date_clause("return_time", a.get("date_from"), a.get("date_to"))
        rows = [
            (
                "线索",
                self.db.scalar(
                    f"select count(*) from crm_clue where deleted=b'0' and tenant_id=%s{c1}",
                    (tenant_id, *p1),
                ),
            ),
            (
                "已转客户线索",
                self.db.scalar(
                    f"select count(*) from crm_clue where deleted=b'0' and tenant_id=%s and transform_status=b'1'{c1}",
                    (tenant_id, *p1),
                ),
            ),
            (
                "客户",
                self.db.scalar(
                    f"select count(*) from crm_customer where deleted=b'0' and tenant_id=%s{c1}",
                    (tenant_id, *p1),
                ),
            ),
            (
                "成交客户",
                self.db.scalar(
                    f"select count(*) from crm_customer where deleted=b'0' and tenant_id=%s and deal_status=b'1'{c1}",
                    (tenant_id, *p1),
                ),
            ),
            (
                "商机",
                self.db.scalar(
                    f"select count(*) from crm_business where deleted=b'0' and tenant_id=%s{c1}",
                    (tenant_id, *p1),
                ),
            ),
            (
                "合同",
                self.db.scalar(
                    f"select count(*) from crm_contract where deleted=b'0' and tenant_id=%s{c2}",
                    (tenant_id, *p2),
                ),
            ),
            (
                "回款",
                self.db.scalar(
                    f"select count(*) from crm_receivable where deleted=b'0' and tenant_id=%s{c3}",
                    (tenant_id, *p3),
                ),
            ),
        ]
        contract_amount = self.db.scalar(
            f"select coalesce(sum(total_price),0) from crm_contract where deleted=b'0' and tenant_id=%s{c2}",
            (tenant_id, *p2),
        )
        receivable_amount = self.db.scalar(
            f"select coalesce(sum(price),0) from crm_receivable where deleted=b'0' and tenant_id=%s{c3}",
            (tenant_id, *p3),
        )
        top = self.db.query(
            f"""
            select c.name, count(ct.id) contract_count, coalesce(sum(ct.total_price),0) amount
            from crm_contract ct
            join crm_customer c
              on c.id=ct.customer_id and c.tenant_id=ct.tenant_id
            where ct.deleted=b'0' and ct.tenant_id=%s{c2.replace("order_date", "ct.order_date")}
            group by c.id,c.name order by amount desc limit %s
            """,
            (tenant_id, *p2, lim),
        )
        lines = [
            "### 客户营销漏斗",
            md_table(["环节", "数量"], rows),
            "",
            f"- 合同金额：{money(contract_amount)} 元",
            f"- 已回款金额：{money(receivable_amount)} 元",
            f"- 回款/合同金额比：{number((float(receivable_amount or 0) / float(contract_amount or 1)) * 100)}%",
            "",
            "#### 合同金额 Top 客户",
            md_table(["客户", "合同数", "合同金额(元)"], [(r["name"], r["contract_count"], money(r["amount"])) for r in top], limit=lim),
            "",
            "口径：线索/客户/商机按创建时间，合同按签单日期，回款按回款时间；仅统计当前工作空间绑定租户内的未删除数据。",
        ]
        return "\n".join(lines), {"scenario": "funnel", "top_rows": top}

    def _customer(self, a: dict, tenant_id: int) -> tuple[str, dict]:
        lim = _safe_limit(a.get("limit"))
        c, p = _date_clause("create_time", a.get("date_from"), a.get("date_to"))
        level = self.db.query(
            f"select coalesce(level,-1) k,count(*) n from crm_customer where deleted=b'0' and tenant_id=%s{c} group by k order by n desc limit %s",
            (tenant_id, *p, lim),
        )
        source = self.db.query(
            f"select coalesce(source,-1) k,count(*) n from crm_customer where deleted=b'0' and tenant_id=%s{c} group by k order by n desc limit %s",
            (tenant_id, *p, lim),
        )
        industry = self.db.query(
            f"select coalesce(industry_id,-1) k,count(*) n from crm_customer where deleted=b'0' and tenant_id=%s{c} group by k order by n desc limit %s",
            (tenant_id, *p, lim),
        )
        focus = self.db.query(
            f"""
            select cu.name, cu.level, cu.industry_id,
                   coalesce(ct.amount,0) amount,
                   coalesce(b.business_count,0) business_count,
                   coalesce(ct.contract_count,0) contract_count
            from crm_customer cu
            left join (
                select tenant_id,customer_id,count(*) business_count
                from crm_business
                where deleted=b'0'
                group by tenant_id,customer_id
            ) b on b.customer_id=cu.id and b.tenant_id=cu.tenant_id
            left join (
                select tenant_id,customer_id,count(*) contract_count,
                       coalesce(sum(total_price),0) amount
                from crm_contract
                where deleted=b'0'
                group by tenant_id,customer_id
            ) ct on ct.customer_id=cu.id and ct.tenant_id=cu.tenant_id
            where cu.deleted=b'0' and cu.tenant_id=%s{c.replace("create_time", "cu.create_time")}
            order by amount desc, business_count desc limit %s
            """,
            (tenant_id, *p, lim),
        )
        lines = [
            "### 客户画像与分层",
            "#### 客户等级分布",
            md_table(["等级ID", "客户数"], [(r["k"], r["n"]) for r in level], limit=lim),
            "",
            "#### 客户来源分布",
            md_table(["来源ID", "客户数"], [(r["k"], r["n"]) for r in source], limit=lim),
            "",
            "#### 行业分布",
            md_table(["行业ID", "客户数"], [(r["k"], r["n"]) for r in industry], limit=lim),
            "",
            "#### 重点客户",
            md_table(["客户", "等级", "行业", "商机数", "合同数", "合同金额(元)"], [(r["name"], r["level"], r["industry_id"], r["business_count"], r["contract_count"], money(r["amount"])) for r in focus], limit=lim),
            "",
            "口径：按客户创建时间筛选；行业/等级/来源为 Yudao 字典 ID，适合在后台字典中继续映射展示名。",
        ]
        return "\n".join(lines), {"scenario": "customer", "rows": {"level": level, "source": source, "industry": industry, "focus": focus}}

    def _receivable(self, a: dict, tenant_id: int) -> tuple[str, dict]:
        lim = _safe_limit(a.get("limit"), default=12)
        c, p = _date_clause("return_time", a.get("date_from"), a.get("date_to"))
        monthly = self.db.query(
            f"""
            select date_format(return_time,'%%Y-%%m') month, count(*) n, coalesce(sum(price),0) amount
            from crm_receivable where deleted=b'0' and tenant_id=%s and return_time is not null{c}
            group by month order by month desc limit %s
            """,
            (tenant_id, *p, lim),
        )
        customers = self.db.query(
            f"""
            select c.name, count(r.id) n, coalesce(sum(r.price),0) amount
            from crm_receivable r
            join crm_customer c
              on c.id=r.customer_id and c.tenant_id=r.tenant_id
            where r.deleted=b'0' and r.tenant_id=%s{c.replace("return_time", "r.return_time")}
            group by c.id,c.name order by amount desc limit %s
            """,
            (tenant_id, *p, lim),
        )
        total = sum(float(r["amount"] or 0) for r in monthly)
        lines = [
            "### 合同回款分析",
            f"- 回款总额：{money(total)} 元",
            f"- 月份数：{len(monthly)}",
            "",
            "#### 月度回款",
            md_table(["月份", "回款笔数", "回款金额(元)"], [(r["month"], r["n"], money(r["amount"])) for r in monthly], limit=lim),
            "",
            "#### 回款 Top 客户",
            md_table(["客户", "回款笔数", "回款金额(元)"], [(r["name"], r["n"], money(r["amount"])) for r in customers], limit=lim),
            "",
            "口径：按 crm_receivable.return_time 统计实际回款记录。",
        ]
        return "\n".join(lines), {"scenario": "receivable", "monthly": monthly, "customers": customers}

    def _followup(self, a: dict, tenant_id: int) -> tuple[str, dict]:
        lim = _safe_limit(a.get("limit"), default=12)
        c, p = _date_clause("create_time", a.get("date_from"), a.get("date_to"))
        monthly = self.db.query(
            f"""
            select date_format(create_time,'%%Y-%%m') month, count(*) n
            from crm_follow_up_record where deleted=b'0' and tenant_id=%s{c}
            group by month order by month desc limit %s
            """,
            (tenant_id, *p, lim),
        )
        by_type = self.db.query(
            f"select coalesce(type,-1) type,count(*) n from crm_follow_up_record where deleted=b'0' and tenant_id=%s{c} group by type order by n desc limit %s",
            (tenant_id, *p, lim),
        )
        overdue = self.db.scalar(
            "select count(*) from crm_customer where deleted=b'0' and tenant_id=%s and contact_next_time < now() and deal_status=b'0'",
            (tenant_id,),
        )
        next7 = self.db.scalar(
            "select count(*) from crm_customer where deleted=b'0' and tenant_id=%s and contact_next_time between now() and date_add(now(), interval 7 day)",
            (tenant_id,),
        )
        lines = [
            "### 客户跟进活跃度",
            f"- 逾期待跟进客户：{overdue or 0}",
            f"- 未来 7 天待跟进客户：{next7 or 0}",
            "",
            "#### 月度跟进记录",
            md_table(["月份", "跟进次数"], [(r["month"], r["n"]) for r in monthly], limit=lim),
            "",
            "#### 跟进方式分布",
            md_table(["跟进类型ID", "次数"], [(r["type"], r["n"]) for r in by_type], limit=lim),
            "",
            "口径：跟进记录按 create_time；待办来自客户 contact_next_time。",
        ]
        return "\n".join(lines), {"scenario": "followup", "monthly": monthly, "by_type": by_type}


class ErpResourceArgs(_DateArgs):
    scenario: Literal["sales", "purchase", "inventory", "partner"] | None = None


class ErpResourceAnalyzeTool:
    name = "erp_resource_analyze"
    metadata = ToolMetadata(
        risk_level="medium",
        data_domains=("yudao.erp", "yudao.erp.demo_seed"),
        side_effect="read",
        audit_level="standard",
        sandbox_profile="read_only",
    )
    description = (
        "企业资源计划 ERP 只读分析工具。scenario=sales 分析销售出库与客户；purchase 分析采购入库与供应商；"
        "inventory 分析库存、存货价值和低库存；partner 分析供应商/客户主数据。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "scenario": {"type": "string", "enum": ["sales", "purchase", "inventory", "partner"], "description": "默认 sales"},
            "date_from": {"type": "string"},
            "date_to": {"type": "string"},
            "limit": {"type": "integer"},
        },
        "additionalProperties": False,
    }

    def __init__(
        self,
        db: YudaoMysqlDB,
        *,
        require_workspace_binding: bool = True,
    ):
        self.db = db
        self._require_workspace_binding = _validate_binding_mode(
            require_workspace_binding
        )

    @property
    def require_workspace_binding(self) -> bool:
        return self._require_workspace_binding

    def preflight_validate_arguments(self, args: dict) -> ToolResult | None:
        return _preflight_yudao_arguments(
            args,
            model_type=ErpResourceArgs,
            message="ERP 分析请求参数无效。",
        )

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        try:
            tenant_id = _require_yudao_tenant(
                ctx,
                expected_project="erp",
                expected_profile="erp",
                require_workspace_binding=self._require_workspace_binding,
            )
        except _YudaoScopeError:
            return _yudao_error(
                message="ERP 分析不可用：工作空间绑定校验失败。",
                error_code="YUDAO_SCOPE_REJECTED",
                retryable=False,
            )
        try:
            a = ErpResourceArgs.model_validate(args).model_dump()
        except Exception:
            return _yudao_error(
                message="ERP 分析请求参数无效。",
                error_code="YUDAO_ARGUMENT_INVALID",
                retryable=False,
            )
        try:
            scenario = a.get("scenario") or "sales"
            if scenario == "purchase":
                content, meta = self._purchase(a, tenant_id)
            elif scenario == "inventory":
                content, meta = self._inventory(a, tenant_id)
            elif scenario == "partner":
                content, meta = self._partner(a, tenant_id)
            else:
                content, meta = self._sales(a, tenant_id)
            return ToolResult(tool_call_id="", content=content, meta={"intent": "erp_resource", **meta})
        except Exception:
            return _yudao_error(
                message="ERP 分析暂时不可用，请稍后重试。",
                error_code="YUDAO_QUERY_FAILED",
                retryable=True,
            )

    def _sales(self, a: dict, tenant_id: int) -> tuple[str, dict]:
        lim = _safe_limit(a.get("limit"), default=12)
        c, p = _date_clause("out_time", a.get("date_from"), a.get("date_to"))
        monthly = self.db.query(
            f"""
            select date_format(out_time,'%%Y-%%m') month, count(*) n, coalesce(sum(total_count),0) qty, coalesce(sum(total_price),0) amount
            from erp_sale_out where deleted=b'0' and tenant_id=%s and out_time is not null{c}
            group by month order by month desc limit %s
            """,
            (tenant_id, *p, lim),
        )
        customers = self.db.query(
            f"""
            select c.name, count(o.id) n, coalesce(sum(o.total_count),0) qty, coalesce(sum(o.total_price),0) amount
            from erp_sale_out o
            join erp_customer c
              on c.id=o.customer_id and c.tenant_id=o.tenant_id
            where o.deleted=b'0' and o.tenant_id=%s{c.replace("out_time", "o.out_time")}
            group by c.id,c.name order by amount desc limit %s
            """,
            (tenant_id, *p, lim),
        )
        lines = [
            "### ERP 销售出库分析",
            f"- 销售出库金额：{money(sum(float(r['amount'] or 0) for r in monthly))} 元",
            f"- 出库数量：{number(sum(float(r['qty'] or 0) for r in monthly))}",
            "",
            "#### 月度销售出库",
            md_table(["月份", "单据数", "出库数量", "出库金额(元)"], [(r["month"], r["n"], number(r["qty"]), money(r["amount"])) for r in monthly], limit=lim),
            "",
            "#### 客户销售 Top",
            md_table(["客户", "单据数", "出库数量", "出库金额(元)"], [(r["name"], r["n"], number(r["qty"]), money(r["amount"])) for r in customers], limit=lim),
            "",
            "口径：按 erp_sale_out.out_time 统计销售出库单。",
        ]
        return "\n".join(lines), {"scenario": "sales", "monthly": monthly, "customers": customers}

    def _purchase(self, a: dict, tenant_id: int) -> tuple[str, dict]:
        lim = _safe_limit(a.get("limit"), default=12)
        c, p = _date_clause("in_time", a.get("date_from"), a.get("date_to"))
        monthly = self.db.query(
            f"""
            select date_format(in_time,'%%Y-%%m') month, count(*) n, coalesce(sum(total_count),0) qty, coalesce(sum(total_price),0) amount
            from erp_purchase_in where deleted=b'0' and tenant_id=%s and in_time is not null{c}
            group by month order by month desc limit %s
            """,
            (tenant_id, *p, lim),
        )
        suppliers = self.db.query(
            f"""
            select s.name, count(i.id) n, coalesce(sum(i.total_count),0) qty, coalesce(sum(i.total_price),0) amount
            from erp_purchase_in i
            join erp_supplier s
              on s.id=i.supplier_id and s.tenant_id=i.tenant_id
            where i.deleted=b'0' and i.tenant_id=%s{c.replace("in_time", "i.in_time")}
            group by s.id,s.name order by amount desc limit %s
            """,
            (tenant_id, *p, lim),
        )
        lines = [
            "### ERP 采购入库分析",
            f"- 采购入库金额：{money(sum(float(r['amount'] or 0) for r in monthly))} 元",
            f"- 入库数量：{number(sum(float(r['qty'] or 0) for r in monthly))}",
            "",
            "#### 月度采购入库",
            md_table(["月份", "单据数", "入库数量", "入库金额(元)"], [(r["month"], r["n"], number(r["qty"]), money(r["amount"])) for r in monthly], limit=lim),
            "",
            "#### 供应商采购 Top",
            md_table(["供应商", "单据数", "入库数量", "入库金额(元)"], [(r["name"], r["n"], number(r["qty"]), money(r["amount"])) for r in suppliers], limit=lim),
            "",
            "口径：按 erp_purchase_in.in_time 统计采购入库单。",
        ]
        return "\n".join(lines), {"scenario": "purchase", "monthly": monthly, "suppliers": suppliers}

    def _inventory(self, a: dict, tenant_id: int) -> tuple[str, dict]:
        lim = _safe_limit(a.get("limit"))
        stock = self.db.query(
            """
            select p.name, sum(s.count) qty, max(p.purchase_price) purchase_price,
                   sum(s.count * p.purchase_price) stock_value, max(p.sale_price) sale_price
            from erp_stock s
            join erp_product p
              on p.id=s.product_id and p.tenant_id=s.tenant_id
            where s.deleted=b'0' and s.tenant_id=%s and p.deleted=b'0'
            group by p.id,p.name order by stock_value desc limit %s
            """,
            (tenant_id, lim),
        )
        low = self.db.query(
            """
            select p.name, sum(s.count) qty, max(p.purchase_price) purchase_price
            from erp_stock s
            join erp_product p
              on p.id=s.product_id and p.tenant_id=s.tenant_id
            where s.deleted=b'0' and s.tenant_id=%s and p.deleted=b'0'
            group by p.id,p.name having qty <= 50 order by qty asc limit %s
            """,
            (tenant_id, lim),
        )
        total_value = self.db.scalar(
            "select coalesce(sum(s.count * p.purchase_price),0) from erp_stock s join erp_product p on p.id=s.product_id and p.tenant_id=s.tenant_id where s.deleted=b'0' and s.tenant_id=%s and p.deleted=b'0'",
            (tenant_id,),
        )
        lines = [
            "### ERP 库存与存货价值",
            f"- 当前存货价值：{money(total_value)} 元",
            "",
            "#### 存货价值 Top 商品",
            md_table(["商品", "库存数量", "采购价", "存货价值(元)", "销售价"], [(r["name"], number(r["qty"]), money(r["purchase_price"]), money(r["stock_value"]), money(r["sale_price"])) for r in stock], limit=lim),
            "",
            "#### 低库存商品",
            md_table(["商品", "库存数量", "采购价"], [(r["name"], number(r["qty"]), money(r["purchase_price"])) for r in low], limit=lim),
            "",
            "口径：按 erp_stock 当前库存快照，价值按商品采购价估算。",
        ]
        return "\n".join(lines), {"scenario": "inventory", "stock": stock, "low": low}

    def _partner(self, a: dict, tenant_id: int) -> tuple[str, dict]:
        lim = _safe_limit(a.get("limit"))
        suppliers = self.db.query(
            "select name, contact, mobile, tax_percent, status from erp_supplier where deleted=b'0' and tenant_id=%s order by sort asc,id desc limit %s",
            (tenant_id, lim),
        )
        customers = self.db.query(
            "select name, contact, mobile, tax_percent, status from erp_customer where deleted=b'0' and tenant_id=%s order by sort asc,id desc limit %s",
            (tenant_id, lim),
        )
        supplier_count = (
            self.db.scalar(
                "select count(*) from erp_supplier where deleted=b'0' and tenant_id=%s",
                (tenant_id,),
            )
            or 0
        )
        customer_count = (
            self.db.scalar(
                "select count(*) from erp_customer where deleted=b'0' and tenant_id=%s",
                (tenant_id,),
            )
            or 0
        )
        lines = [
            "### ERP 往来伙伴主数据",
            f"- 供应商总数：{supplier_count}",
            f"- ERP 客户总数：{customer_count}",
            "",
            "#### 供应商样本",
            md_table(["供应商", "联系人", "手机", "税率", "状态"], [(r["name"], r["contact"], r["mobile"], r["tax_percent"], r["status"]) for r in suppliers], limit=lim),
            "",
            "#### 客户样本",
            md_table(["客户", "联系人", "手机", "税率", "状态"], [(r["name"], r["contact"], r["mobile"], r["tax_percent"], r["status"]) for r in customers], limit=lim),
            "",
            "口径：ERP 供应商/客户主数据快照。",
        ]
        return "\n".join(lines), {"scenario": "partner", "suppliers": suppliers, "customers": customers}


class MallOperationArgs(_DateArgs):
    scenario: Literal["sales", "product", "member", "aftersale", "traffic"] | None = None


class MallOperationAnalyzeTool:
    name = "mall_operation_analyze"
    metadata = ToolMetadata(
        risk_level="medium",
        data_domains=("yudao.mall", "yudao.mall.demo_seed"),
        side_effect="read",
        audit_level="standard",
        sandbox_profile="read_only",
    )
    description = (
        "电商运营商城只读分析工具。scenario=sales 分析交易 GMV、订单状态和商品销售；product 分析商品/SKU/库存；"
        "member 分析会员增长和等级；aftersale 分析售后退款；traffic 分析浏览、收藏、加购、评论。金额单位自动从分转换为元。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "scenario": {"type": "string", "enum": ["sales", "product", "member", "aftersale", "traffic"], "description": "默认 sales"},
            "date_from": {"type": "string"},
            "date_to": {"type": "string"},
            "limit": {"type": "integer"},
        },
        "additionalProperties": False,
    }

    def __init__(
        self,
        db: YudaoMysqlDB,
        *,
        require_workspace_binding: bool = True,
    ):
        self.db = db
        self._require_workspace_binding = _validate_binding_mode(
            require_workspace_binding
        )

    @property
    def require_workspace_binding(self) -> bool:
        return self._require_workspace_binding

    def preflight_validate_arguments(self, args: dict) -> ToolResult | None:
        return _preflight_yudao_arguments(
            args,
            model_type=MallOperationArgs,
            message="商城分析请求参数无效。",
        )

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        try:
            tenant_id = _require_yudao_tenant(
                ctx,
                expected_project="mall",
                expected_profile="mall",
                require_workspace_binding=self._require_workspace_binding,
            )
        except _YudaoScopeError:
            return _yudao_error(
                message="商城分析不可用：工作空间绑定校验失败。",
                error_code="YUDAO_SCOPE_REJECTED",
                retryable=False,
            )
        try:
            a = MallOperationArgs.model_validate(args).model_dump()
        except Exception:
            return _yudao_error(
                message="商城分析请求参数无效。",
                error_code="YUDAO_ARGUMENT_INVALID",
                retryable=False,
            )
        try:
            scenario = a.get("scenario") or "sales"
            if scenario == "product":
                content, meta = self._product(a, tenant_id)
            elif scenario == "member":
                content, meta = self._member(a, tenant_id)
            elif scenario == "aftersale":
                content, meta = self._aftersale(a, tenant_id)
            elif scenario == "traffic":
                content, meta = self._traffic(a, tenant_id)
            else:
                content, meta = self._sales(a, tenant_id)
            return ToolResult(tool_call_id="", content=content, meta={"intent": "mall_operation", **meta})
        except Exception:
            return _yudao_error(
                message="商城分析暂时不可用，请稍后重试。",
                error_code="YUDAO_QUERY_FAILED",
                retryable=True,
            )

    def _sales(self, a: dict, tenant_id: int) -> tuple[str, dict]:
        lim = _safe_limit(a.get("limit"), default=12)
        c, p = _date_clause("create_time", a.get("date_from"), a.get("date_to"))
        monthly = self.db.query(
            f"""
            select date_format(create_time,'%%Y-%%m') month, count(*) orders, coalesce(sum(pay_price),0) gmv,
                   coalesce(sum(refund_price),0) refund
            from trade_order where deleted=b'0' and tenant_id=%s{c}
            group by month order by month desc limit %s
            """,
            (tenant_id, *p, lim),
        )
        status = self.db.query(
            f"select status,count(*) n,coalesce(sum(pay_price),0) gmv from trade_order where deleted=b'0' and tenant_id=%s{c} group by status order by n desc limit %s",
            (tenant_id, *p, lim),
        )
        top = self.db.query(
            f"""
            select i.spu_name, sum(i.count) qty, coalesce(sum(i.pay_price),0) amount
            from trade_order_item i
            join trade_order o
              on o.id=i.order_id and o.tenant_id=i.tenant_id
            where i.deleted=b'0' and i.tenant_id=%s and o.deleted=b'0'{c.replace("create_time", "o.create_time")}
            group by i.spu_id,i.spu_name order by amount desc limit %s
            """,
            (tenant_id, *p, lim),
        )
        lines = [
            "### 电商交易运营分析",
            f"- GMV：{money(sum(float(r['gmv'] or 0) for r in monthly), cents=True)} 元",
            f"- 退款金额：{money(sum(float(r['refund'] or 0) for r in monthly), cents=True)} 元",
            f"- 订单数：{sum(int(r['orders'] or 0) for r in monthly):,}",
            "",
            "#### 月度交易",
            md_table(["月份", "订单数", "GMV(元)", "退款(元)"], [(r["month"], r["orders"], money(r["gmv"], cents=True), money(r["refund"], cents=True)) for r in monthly], limit=lim),
            "",
            "#### 订单状态分布",
            md_table(["状态ID", "订单数", "GMV(元)"], [(r["status"], r["n"], money(r["gmv"], cents=True)) for r in status], limit=lim),
            "",
            "#### 商品销售 Top",
            md_table(["商品", "销量", "销售额(元)"], [(r["spu_name"], r["qty"], money(r["amount"], cents=True)) for r in top], limit=lim),
            "",
            "口径：交易金额字段为分，已换算为元；按 trade_order.create_time 统计。",
        ]
        return "\n".join(lines), {"scenario": "sales", "monthly": monthly, "status": status, "top": top}

    def _product(self, a: dict, tenant_id: int) -> tuple[str, dict]:
        lim = _safe_limit(a.get("limit"))
        status = self.db.query(
            "select status,count(*) n,coalesce(sum(stock),0) stock,coalesce(sum(sales_count),0) sales from product_spu where deleted=b'0' and tenant_id=%s group by status order by n desc",
            (tenant_id,),
        )
        top_stock = self.db.query(
            """
            select name, price, stock, sales_count, browse_count
            from product_spu where deleted=b'0' and tenant_id=%s
            order by stock desc limit %s
            """,
            (tenant_id, lim),
        )
        sku_stock = self.db.query(
            """
            select p.name, sum(s.stock) stock, min(s.price) min_price, max(s.price) max_price, sum(s.sales_count) sales
            from product_sku s
            join product_spu p
              on p.id=s.spu_id and p.tenant_id=s.tenant_id
            where s.deleted=b'0' and s.tenant_id=%s and p.deleted=b'0'
            group by p.id,p.name order by stock desc limit %s
            """,
            (tenant_id, lim),
        )
        spu_count = (
            self.db.scalar(
                "select count(*) from product_spu where deleted=b'0' and tenant_id=%s",
                (tenant_id,),
            )
            or 0
        )
        sku_count = (
            self.db.scalar(
                "select count(*) from product_sku where deleted=b'0' and tenant_id=%s",
                (tenant_id,),
            )
            or 0
        )
        lines = [
            "### 商品与库存运营",
            f"- 商品 SPU：{spu_count}",
            f"- 商品 SKU：{sku_count}",
            "",
            "#### 商品状态",
            md_table(["状态ID", "SPU数", "库存", "销量"], [(r["status"], r["n"], r["stock"], r["sales"]) for r in status], limit=lim),
            "",
            "#### SPU 库存 Top",
            md_table(["商品", "价格(元)", "库存", "销量", "浏览"], [(r["name"], money(r["price"], cents=True), r["stock"], r["sales_count"], r["browse_count"]) for r in top_stock], limit=lim),
            "",
            "#### SKU 库存 Top",
            md_table(["商品", "SKU库存", "最低价(元)", "最高价(元)", "SKU销量"], [(r["name"], r["stock"], money(r["min_price"], cents=True), money(r["max_price"], cents=True), r["sales"]) for r in sku_stock], limit=lim),
            "",
            "口径：商品价格/库存来自 product_spu/product_sku 当前快照。",
        ]
        return "\n".join(lines), {"scenario": "product", "status": status, "top_stock": top_stock, "sku_stock": sku_stock}

    def _member(self, a: dict, tenant_id: int) -> tuple[str, dict]:
        lim = _safe_limit(a.get("limit"), default=12)
        c, p = _date_clause("create_time", a.get("date_from"), a.get("date_to"))
        monthly = self.db.query(
            f"select date_format(create_time,'%%Y-%%m') month,count(*) n from member_user where deleted=b'0' and tenant_id=%s{c} group by month order by month desc limit %s",
            (tenant_id, *p, lim),
        )
        level = self.db.query(
            f"select coalesce(level_id,0) level_id,count(*) n,coalesce(avg(point),0) avg_point,coalesce(avg(experience),0) avg_exp from member_user where deleted=b'0' and tenant_id=%s{c} group by level_id order by n desc limit %s",
            (tenant_id, *p, lim),
        )
        member_count = (
            self.db.scalar(
                "select count(*) from member_user where deleted=b'0' and tenant_id=%s",
                (tenant_id,),
            )
            or 0
        )
        lines = [
            "### 会员增长与分层",
            f"- 会员总数：{member_count}",
            "",
            "#### 月度新增会员",
            md_table(["月份", "新增会员"], [(r["month"], r["n"]) for r in monthly], limit=lim),
            "",
            "#### 会员等级分布",
            md_table(["等级ID", "会员数", "平均积分", "平均经验"], [(r["level_id"], r["n"], number(r["avg_point"], 1), number(r["avg_exp"], 1)) for r in level], limit=lim),
            "",
            "口径：按 member_user.create_time 统计新增，等级为 Yudao 会员等级 ID。",
        ]
        return "\n".join(lines), {"scenario": "member", "monthly": monthly, "level": level}

    def _aftersale(self, a: dict, tenant_id: int) -> tuple[str, dict]:
        lim = _safe_limit(a.get("limit"), default=12)
        c, p = _date_clause("create_time", a.get("date_from"), a.get("date_to"))
        status = self.db.query(
            f"select status,count(*) n,coalesce(sum(refund_price),0) amount from trade_after_sale where deleted=b'0' and tenant_id=%s{c} group by status order by n desc limit %s",
            (tenant_id, *p, lim),
        )
        products = self.db.query(
            f"select spu_name,count(*) n,coalesce(sum(refund_price),0) amount from trade_after_sale where deleted=b'0' and tenant_id=%s{c} group by spu_id,spu_name order by amount desc limit %s",
            (tenant_id, *p, lim),
        )
        lines = [
            "### 售后与退款分析",
            f"- 售后单数：{sum(int(r['n'] or 0) for r in status):,}",
            f"- 申请/退款金额：{money(sum(float(r['amount'] or 0) for r in status), cents=True)} 元",
            "",
            "#### 售后状态",
            md_table(["状态ID", "售后单数", "金额(元)"], [(r["status"], r["n"], money(r["amount"], cents=True)) for r in status], limit=lim),
            "",
            "#### 售后商品 Top",
            md_table(["商品", "售后单数", "金额(元)"], [(r["spu_name"], r["n"], money(r["amount"], cents=True)) for r in products], limit=lim),
            "",
            "口径：按 trade_after_sale.create_time 统计，金额字段为分。",
        ]
        return "\n".join(lines), {"scenario": "aftersale", "status": status, "products": products}

    def _traffic(self, a: dict, tenant_id: int) -> tuple[str, dict]:
        lim = _safe_limit(a.get("limit"))
        browse = self.db.query(
            """
            select p.name, count(h.id) browse_count
            from product_browse_history h
            join product_spu p
              on p.id=h.spu_id and p.tenant_id=h.tenant_id
            where h.deleted=b'0' and h.tenant_id=%s and p.deleted=b'0'
            group by p.id,p.name order by browse_count desc limit %s
            """,
            (tenant_id, lim),
        )
        fav = self.db.query(
            """
            select p.name, count(f.id) favorite_count
            from product_favorite f
            join product_spu p
              on p.id=f.spu_id and p.tenant_id=f.tenant_id
            where f.deleted=b'0' and f.tenant_id=%s and p.deleted=b'0'
            group by p.id,p.name order by favorite_count desc limit %s
            """,
            (tenant_id, lim),
        )
        carts = self.db.query(
            """
            select p.name, sum(c.count) cart_count
            from trade_cart c
            join product_spu p
              on p.id=c.spu_id and p.tenant_id=c.tenant_id
            where c.deleted=b'0' and c.tenant_id=%s and p.deleted=b'0'
            group by p.id,p.name order by cart_count desc limit %s
            """,
            (tenant_id, lim),
        )
        browse_count = (
            self.db.scalar(
                "select count(*) from product_browse_history where deleted=b'0' and tenant_id=%s",
                (tenant_id,),
            )
            or 0
        )
        favorite_count = (
            self.db.scalar(
                "select count(*) from product_favorite where deleted=b'0' and tenant_id=%s",
                (tenant_id,),
            )
            or 0
        )
        cart_count = (
            self.db.scalar(
                "select count(*) from trade_cart where deleted=b'0' and tenant_id=%s",
                (tenant_id,),
            )
            or 0
        )
        lines = [
            "### 流量、收藏与加购分析",
            f"- 浏览记录：{browse_count}",
            f"- 收藏记录：{favorite_count}",
            f"- 购物车记录：{cart_count}",
            "",
            "#### 浏览 Top 商品",
            md_table(["商品", "浏览次数"], [(r["name"], r["browse_count"]) for r in browse], limit=lim),
            "",
            "#### 收藏 Top 商品",
            md_table(["商品", "收藏次数"], [(r["name"], r["favorite_count"]) for r in fav], limit=lim),
            "",
            "#### 加购 Top 商品",
            md_table(["商品", "加购件数"], [(r["name"], r["cart_count"]) for r in carts], limit=lim),
            "",
            "口径：流量记录为商城行为表当前未删除数据。",
        ]
        return "\n".join(lines), {"scenario": "traffic", "browse": browse, "favorite": fav, "cart": carts}
