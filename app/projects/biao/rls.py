"""biao 行级安全(RLS)：从可信身份(ctx.identity.attrs)解析地区数据域 —— 集中于此一处。

fail-closed 策略（绝不因"解析不出范围"而返回全表）：
  data_scope == ALL                         → 全局不限（合法不过滤，如管理员/全局角色）
  region_scope 有值                          → 按该地区过滤
  data_scope 受限(DEPT/SELF/CUSTOM…)且无地区值 → 拒绝（受限角色却拿不到范围 = 越权风险，宁拒不放全表）
  data_scope 未知('')                        → 由 _ALLOW_UNSCOPED 兜底
        （yudao 降级端点 get-permission-info 只给 roles、不给 dataScope；现网走这条，故默认放行保可用。
         生产接入定制 get-agent-permission 端点拿到真实 dataScope 后，应把 rls_allow_unscoped 置 False。）

Move 3 会把 RLS 抽成 per-project 策略对象（华晋按 矿/部门 轴）；现集中此处作为唯一改动点。
"""
from __future__ import annotations

from vango_harness.context import RunContext

_ALLOW_UNSCOPED = True

RLS_DENIED = "无数据域授权：你的账号未配置数据范围，已拒绝返回数据（请联系管理员配置数据范围）。"


def set_unscoped_policy(allow: bool) -> None:
    """配置 data_scope 未知时是否放行（启动期由 config 注入）。生产应 False。"""
    global _ALLOW_UNSCOPED
    _ALLOW_UNSCOPED = bool(allow)


def resolve_region_filter(ctx: RunContext) -> tuple[str | None, bool]:
    """→ (region_or_None, allowed)。allowed=False 时工具必须拒绝(fail-closed)，绝不返回全表。"""
    attrs = ctx.identity.attrs or {}
    raw = attrs.get("data_scope")
    data_scope = str(raw).strip().upper() if raw not in (None, "") else ""  # 显式归一：falsy 非串(0/False)不漏成空
    region = str(attrs.get("region_scope") or "").strip()
    if data_scope == "ALL":
        return None, True          # 全局：合法不过滤
    if region:
        return region, True        # 有明确地区域：按地区过滤
    if data_scope:                 # 受限角色但无地区值 → 拒绝（fail-closed）
        return None, False
    return (None, True) if _ALLOW_UNSCOPED else (None, False)  # data_scope 未知（降级）：按配置兜底
