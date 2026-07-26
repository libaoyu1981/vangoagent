"""Move1 解耦：内核中立（通用 router 无业务词）+ biao RLS fail-closed。"""
from app.projects.biao.intent import BIAO_INTENT_DEFAULT, BIAO_INTENT_KEYWORDS
from app.projects.biao.rls import resolve_region_filter, set_unscoped_policy
from vango_harness.context import Identity, RunContext
from vango_harness.router.intent import route


def _ctx(attrs=None):
    return RunContext(run_id="r", thread_id="t", identity=Identity(user_id="u", attrs=attrs or {}))


# ---- 内核 router 通用（业务词表在项目层）----
def test_router_neutral_without_keywords():
    # 不传词表 → 通用默认；内核不含任何业务词
    assert route(_ctx(), "某地多少产量进尺") == "general"


def test_router_with_biao_keywords():
    assert route(_ctx(), "某地多少产量", BIAO_INTENT_KEYWORDS, BIAO_INTENT_DEFAULT) == "ask_data"
    assert route(_ctx(), "出一份月报简报", BIAO_INTENT_KEYWORDS, BIAO_INTENT_DEFAULT) == "report"
    assert route(_ctx(), "随便聊聊", BIAO_INTENT_KEYWORDS, BIAO_INTENT_DEFAULT) == "ask_knowledge"


# ---- RLS fail-closed ----
def test_rls_all_scope_unrestricted():
    region, allowed = resolve_region_filter(_ctx({"data_scope": "ALL"}))
    assert allowed and region is None  # 全局：放行不过滤


def test_rls_region_value_filters():
    region, allowed = resolve_region_filter(_ctx({"data_scope": "DEPT", "region_scope": "新疆"}))
    assert allowed and region == "新疆"


def test_rls_restricted_without_region_denied():
    _, allowed = resolve_region_filter(_ctx({"data_scope": "DEPT"}))
    assert not allowed  # 受限角色却无地区值 → fail-closed 拒绝（不返回全表）


def test_rls_data_scope_normalized():
    # 大小写/前后空白归一：" all " 视作 ALL（放行）
    region, allowed = resolve_region_filter(_ctx({"data_scope": " all "}))
    assert allowed and region is None
    # falsy 非串(False)不漏成空 → 受限分支拒绝（修复 or "" 的归一洞）
    _, allowed = resolve_region_filter(_ctx({"data_scope": False, "region_scope": ""}))
    assert not allowed


def test_rls_unknown_scope_governed_by_flag():
    try:
        set_unscoped_policy(True)
        _, allowed = resolve_region_filter(_ctx({}))
        assert allowed  # 未知 data_scope + 放行（现网降级端点）
        set_unscoped_policy(False)
        _, allowed = resolve_region_filter(_ctx({}))
        assert not allowed  # 未知 + 关闭 → 拒绝（生产应如此）
    finally:
        set_unscoped_policy(False)  # 复位到当前 fail-close 默认，避免污染其它测试
