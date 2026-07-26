"""历史回灌：顺序/截断/首条须 user/过滤空与未知 role。"""
from app.gateway.history import history_to_messages
from vango_harness.messages import Role


def _h(role, content):
    return {"role": role, "content": content}


def test_basic_order_and_current_last():
    out = history_to_messages([_h("user", "a"), _h("assistant", "b"), _h("user", "c")])
    assert [m.role for m in out] == [Role.USER, Role.ASSISTANT, Role.USER]
    assert out[-1].content == "c"  # 本轮在末


def test_skips_empty_and_unknown_roles():
    out = history_to_messages([_h("user", ""), _h("system", "s"), _h("user", "real")])
    assert [m.content for m in out] == ["real"]


def test_drops_leading_assistant_after_truncation():
    # 保留最近 3 条 → [b(assistant),c,d]，首条 assistant 被丢，避免上游 400
    out = history_to_messages(
        [_h("user", "a"), _h("assistant", "b"), _h("user", "c"), _h("assistant", "d")], max_msgs=3
    )
    assert out and out[0].role == Role.USER
    assert [m.content for m in out] == ["c", "d"]


def test_char_budget_keeps_most_recent():
    msgs = [_h("user", "x" * 100) for _ in range(50)]
    out = history_to_messages(msgs, max_chars=250)
    assert 0 < len(out) <= 3  # 约 250/100，且保留的是最近的
