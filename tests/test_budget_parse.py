"""预算解析：合法金额 / 污染场景修复(标段号·年份·多金额·比例·单价) / 不可解析 / 关键词锚定。"""
from app.projects.biao.budget import fmt_money, parse_budget


def test_legit_amounts():
    assert parse_budget("261000元") == 261000
    assert parse_budget("500万元") == 5_000_000
    assert parse_budget("3.5亿元") == 350_000_000
    assert parse_budget("1,234,567元") == 1234567
    assert abs(parse_budget("371.039318万元") - 3_710_393.18) < 1


def test_pollution_fixed():
    assert parse_budget("第1标段：800万元") == 8_000_000        # 不取标段号 1
    assert parse_budget("2024年立项预算500万元") == 5_000_000    # 不取年份 2024
    assert parse_budget("标段一2万元标段二300万元") == 3_000_000  # 多金额取最大
    assert parse_budget("120%") is None                         # 比例非金额
    assert parse_budget("中标单价760元/部") is None              # 单价/周期非总额
    assert parse_budget("电费0.85元/度") is None


def test_unparseable():
    for x in ("面议", "详见招标文件", "", None):
        assert parse_budget(x) is None


def test_keyword_anchoring():
    # 优先预算关键词邻近值，而非串内更大的无关数字（产值）
    assert parse_budget("本项目预算50万元，公司年产值2000万元") == 500_000


def test_fmt_money():
    assert fmt_money(None) == "—"
    assert "亿" in fmt_money(3.5e8) and "万" in fmt_money(5e6)
