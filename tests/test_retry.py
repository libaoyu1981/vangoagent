"""模型层重试：状态码分类 / Retry-After(数值+HTTP-date) / 退避封顶。"""
import asyncio

import httpx

from vango_harness.models import retry
from vango_harness.models.retry import _retry_after_seconds, backoff_sleep, is_retryable


def _http_err(status: int, headers: dict | None = None) -> httpx.HTTPStatusError:
    req = httpx.Request("GET", "http://x")
    resp = httpx.Response(status, headers=headers or {}, request=req)
    return httpx.HTTPStatusError("e", request=req, response=resp)


def test_retryable_status():
    for s in (408, 409, 425, 429, 500, 502, 503, 504, 529):
        assert is_retryable(_http_err(s)), s
    for s in (400, 401, 403, 404, 422):
        assert not is_retryable(_http_err(s)), s


def test_retryable_transport_and_other():
    assert is_retryable(httpx.ConnectError("x"))
    assert is_retryable(httpx.ReadTimeout("x"))
    assert not is_retryable(ValueError("x"))


def test_retry_after_numeric():
    assert _retry_after_seconds(_http_err(429, {"retry-after": "12"})) == 12.0


def test_retry_after_http_date():
    s = _retry_after_seconds(_http_err(503, {"retry-after": "Wed, 21 Oct 2099 07:28:00 GMT"}))
    assert s is not None and s > 0  # 远期日期 → 正秒数（不再退回指数退避）


def test_retry_after_absent_or_garbage():
    assert _retry_after_seconds(_http_err(429)) is None
    assert _retry_after_seconds(_http_err(429, {"retry-after": "not-a-date"})) is None


def test_backoff_capped_after_jitter(monkeypatch):
    captured = {}

    async def fake_sleep(d):
        captured["d"] = d

    monkeypatch.setattr(retry.asyncio, "sleep", fake_sleep)
    # 高 attempt：未修复前 raw 封顶后再乘 1.25 会到 40s；修复后须 ≤ cap
    asyncio.run(backoff_sleep(20, _http_err(500), base=0.5, cap=32.0))
    assert 0 < captured["d"] <= 32.0


def test_backoff_honors_retry_after(monkeypatch):
    captured = {}

    async def fake_sleep(d):
        captured["d"] = d

    monkeypatch.setattr(retry.asyncio, "sleep", fake_sleep)
    asyncio.run(backoff_sleep(0, _http_err(429, {"retry-after": "7"}), cap=32.0))
    assert captured["d"] == 7.0
