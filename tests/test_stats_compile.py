"""notice_stats DSL→SQL 编译：白名单维度 / 参数化防注入 / limit 上限 / 不分组总数 / LIKE 通配转义 / 日期校验。"""
import pytest

from app.projects.biao.notice_db import esc_like
from app.projects.biao.notice_stats_tool import NoticeStatsArgs, NoticeStatsTool


def _c(args):
    return NoticeStatsTool(None)._compile(args)  # _compile 不用 db


def test_esc_like_escapes_wildcards():
    assert esc_like("100%off_x") == "100\\%off\\_x"


def test_like_value_escaped_with_escape_clause():
    sql, params = _c({"keyword": "50%_test"})
    assert "escape" in sql.lower()              # 带 ESCAPE 子句
    assert "50\\%\\_test" in params[0]          # 值内 %/_ 被转义，不再过度匹配


def test_date_validator():
    NoticeStatsArgs.model_validate({"date_from": "2026-06-01", "date_to": "2026-06-30"})  # 合法
    with pytest.raises(Exception):
        NoticeStatsArgs.model_validate({"date_from": "2026-06"})   # 非完整日期 → 拒
    with pytest.raises(Exception):
        NoticeStatsArgs.model_validate({"date_to": "2026/06/01"})  # 错分隔符 → 拒


def test_group_by_whitelist_filters_injection():
    sql, _ = _c({"group_by": ["region_name", "evil); drop table notices;--"]})
    assert "region_name" in sql and "drop" not in sql.lower()  # 非白名单维度被丢弃


def test_where_fully_parameterized():
    sql, params = _c({"region": "陕西", "keyword": "电梯"})
    assert "%s" in sql                              # 占位符
    assert "%陕西%" in params and "%电梯%" in params  # 值进 params
    assert "陕西" not in sql and "电梯" not in sql    # 值绝不进 SQL 文本


def test_limit_capped_at_max():
    sql, _ = _c({"group_by": ["region_name"], "limit": 99999})
    assert "limit 200" in sql.lower()  # MAX_LIMIT=200


def test_no_group_returns_total():
    sql, _ = _c({})
    assert "group by" not in sql.lower() and "count(*)" in sql.lower()


def test_industry_code_uppercased_param():
    _, params = _c({"industry_code": "c"})
    assert "C" in params  # 行业码归一为大写
