"""Batch2：收口空兜底 / config 校验 / yudao 负缓存+驱逐 / 工具 args_model 拒多余/缺必填。"""
import asyncio

import pytest

from app.gateway.auth.yudao import TransientAuthError, YudaoAuth
from app.projects.biao.budget_tool import NoticeBudgetArgs
from app.projects.biao.notice_search_tool import NoticeSearchArgs
from app.projects.biao.report_tool import NoticeReportArgs
from vango_harness import config as C
from vango_harness.loop import _final_content


def test_final_content_empty_fallback():
    assert _final_content("", None).strip()              # 空 → 兜底非空气泡
    assert _final_content("正常答案", None) == "正常答案"
    assert "截断" in _final_content("半截", "length")     # length → 截断标注


def test_config_required_detection():
    cfg = {"default_model": "x"}  # 缺 default_embedding
    # 内核 _REQUIRED 仅框架级键，项目键（biao.pg_dsn）已移出内核，保持 loader 中立
    assert "biao.pg_dsn" not in C._REQUIRED
    assert "default_embedding" in [p for p in C._REQUIRED if C._get(cfg, p) in (None, "")]
    # app 通过 required=[...] 追加部署键，与内核键合并校验
    keys = C._REQUIRED + ["biao.pg_dsn"]
    missing = [p for p in keys if C._get(cfg, p) in (None, "")]
    assert "biao.pg_dsn" in missing and "default_embedding" in missing
    assert C._get({"a": {"b": 1}}, "a.b") == 1 and C._get({}, "a.b") is None


def test_yudao_negative_cache_and_evict():
    a = YudaoAuth(base_url="http://x", mode="mock")
    assert asyncio.run(a.resolve("nope")) is None and "nope" in a._cache  # 负缓存
    ident = asyncio.run(a.resolve("tok-alice"))
    assert ident and "admin" in ident.roles
    assert ident.permissions == ["*"]
    for i in range(a._MAX_CACHE + 50):
        a._cache[f"k{i}"] = (1e18, None)
    a._evict(0)
    assert len(a._cache) <= a._MAX_CACHE  # 超上限被驱逐


def test_yudao_transient_not_negative_cached(monkeypatch):
    a = YudaoAuth(base_url="http://x", mode="real")

    async def _boom(_tok):
        raise TransientAuthError()

    monkeypatch.setattr(a, "_fetch", _boom)
    assert asyncio.run(a.resolve("legit")) is None  # 瞬时故障本次拒绝
    assert "legit" not in a._cache                   # 但不负缓存 → 下次立即重试穿透


def test_tools_args_model_validation():
    NoticeSearchArgs.model_validate({"query": "q"})       # 合法
    NoticeReportArgs.model_validate({})
    NoticeBudgetArgs.model_validate({"min_wan": 50})
    with pytest.raises(Exception):
        NoticeSearchArgs.model_validate({})               # query 必填缺失
    for M in (NoticeSearchArgs, NoticeReportArgs, NoticeBudgetArgs):
        with pytest.raises(Exception):
            M.model_validate({"bogus_field": 1, "query": "q"})  # 多余字段被拒(extra=forbid)
