"""Move2 解耦：Project 注册表/解析器 + BiaoProject 束契约（加项目=注册一行）。"""
import pytest

from app.persistence.memory_repo import MemoryRepository
from app.projects.base import Project, ProjectRegistry
from app.projects.biao.intent import BIAO_INTENT_DEFAULT
from app.projects.biao.project import BiaoProject


class _Stub:
    key = "stub"
    default_skill = "s"
    sub_prompt = "p"
    intent_keywords = {}
    intent_default = "g"
    mcp_rls_attrs = ()

    def build_tools(self):
        return []


def test_registry_resolve_default_and_header():
    reg = ProjectRegistry(default_key="stub")
    reg.register(_Stub())
    assert reg.resolve(None).key == "stub"        # 无 header → 默认
    assert reg.resolve("stub").key == "stub"      # 显式且已注册
    assert reg.resolve("unknown").key == "stub"   # 未知请求 → 回退默认
    assert reg.get("stub").key == "stub" and reg.get("nope") is None
    assert [p.key for p in reg.all()] == ["stub"]


def test_registry_unknown_default_is_none():
    reg = ProjectRegistry(default_key="missing")
    assert reg.resolve(None) is None              # 默认未注册 → None（host 应返 400）


def test_biao_project_satisfies_protocol_and_contract():
    p = BiaoProject({"biao": {"default_skill": "biao-assistant"}}, root=None)
    assert isinstance(p, Project)                 # 满足 Project 协议（runtime_checkable）
    assert p.key == "biao" and p.default_skill == "biao-assistant"
    assert p.intent_default == BIAO_INTENT_DEFAULT
    assert "region_scope" in p.mcp_rls_attrs and "data_scope" in p.mcp_rls_attrs


def test_biao_default_skill_fallback():
    p = BiaoProject({}, root=None)               # 缺 biao.default_skill → 兜底
    assert p.default_skill == "biao-assistant"


def test_memory_add_rejects_empty_project(tmp_path):
    # 不再兜底 "biao"：空 project 快失败，避免跨项目记忆串桶
    r = MemoryRepository(str(tmp_path / "m.db"))
    with pytest.raises(ValueError):
        r.add("u1", "", "user", "n", "c", [1.0, 0.0, 0.0])
