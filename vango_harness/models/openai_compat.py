"""OpenAI 兼容 provider（P0 唯一）。对接 GLM-5.2 / DeepSeek / Qwen / 本地 vLLM。

注意：base_url 已含 /api/paas/v4（智谱），路径固定拼 /chat/completions，
不强制拼 /v1 —— 规避智谱接口 404 的常见坑。
"""
from __future__ import annotations

import json
from typing import AsyncIterator

import httpx

from ..messages import Message, Role, ToolCall
from .base import ChatChunk, ChatResponse, ModelRequest, ToolCallDelta
from .retry import backoff_sleep, is_retryable


class OpenAICompatModel:
    def __init__(
        self,
        name: str,
        base_url: str,
        model: str,
        api_key: str,
        temperature: float = 0.6,
        max_tokens: int | None = None,
        timeout: float = 120.0,
        max_retries: int = 4,
        stream_include_usage: bool = False,
        **_,
    ):
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.max_retries = max_retries
        self.stream_include_usage = stream_include_usage

    # ---- 请求构造 ----
    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def _payload(self, req: ModelRequest, stream: bool) -> dict:
        payload = {
            "model": self.model,
            "messages": [self._encode(m) for m in req.messages],
            "temperature": self.temperature,
            "stream": stream,
        }
        if self.max_tokens:
            payload["max_tokens"] = self.max_tokens
        if req.tools:
            payload["tools"] = req.tools
        if stream and self.stream_include_usage:
            payload["stream_options"] = {"include_usage": True}
        payload.update(req.extra or {})
        return payload

    @staticmethod
    def _encode(m: Message) -> dict:
        d: dict = {"role": m.role.value}
        if m.content is not None:
            d["content"] = m.content
        if m.tool_calls:
            d["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": json.dumps(tc.arguments, ensure_ascii=False)},
                }
                for tc in m.tool_calls
            ]
        if m.tool_call_id:
            d["tool_call_id"] = m.tool_call_id
        if m.name:
            d["name"] = m.name
        return d

    @property
    def _url(self) -> str:
        return f"{self.base_url}/chat/completions"

    # ---- 流式 ----
    # 重试纪律：只在【尚未吐出任何 chunk】时重试（连接失败/非2xx 在 raise_for_status 前发生）；
    # 一旦开始流式就不再重试——否则会向调用方重复吐 token。
    async def stream(self, req: ModelRequest) -> AsyncIterator[ChatChunk]:
        for attempt in range(self.max_retries + 1):
            yielded = False
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    async with client.stream(
                        "POST", self._url, headers=self._headers(), json=self._payload(req, True)
                    ) as resp:
                        if resp.status_code >= 400:
                            await resp.aread()  # 触发 .text 可用，便于 raise_for_status 带上下文
                        resp.raise_for_status()
                        async for line in resp.aiter_lines():
                            if not line or not line.startswith("data:"):
                                continue
                            data = line[5:].strip()
                            if data == "[DONE]":
                                return
                            obj = json.loads(data)
                            choices = obj.get("choices") or []
                            if obj.get("usage") and not choices:
                                yielded = True
                                yield ChatChunk(usage=obj.get("usage") or {})
                                continue
                            if not choices:
                                continue
                            choice = choices[0]
                            delta = choice.get("delta", {})
                            tcds = []
                            for tc in (delta.get("tool_calls") or []):
                                fn = tc.get("function") or {}
                                tcds.append(ToolCallDelta(
                                    index=tc.get("index", 0), id=tc.get("id"),
                                    name=fn.get("name"), arguments=fn.get("arguments"),
                                ))
                            yielded = True
                            yield ChatChunk(
                                delta_content=delta.get("content"),
                                delta_reasoning=delta.get("reasoning_content"),
                                tool_call_deltas=tcds,
                                finish_reason=choice.get("finish_reason"),
                                usage=obj.get("usage") or {},
                            )
                return
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                if yielded or attempt >= self.max_retries or not is_retryable(e):
                    raise
                await backoff_sleep(attempt, e)

    # ---- 非流式 ----（非流式无部分输出，重试干净）
    async def complete(self, req: ModelRequest) -> ChatResponse:
        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    resp = await client.post(self._url, headers=self._headers(), json=self._payload(req, False))
                    resp.raise_for_status()
                    obj = resp.json()
                choice = obj["choices"][0]
                raw = choice["message"]
                tool_calls = [
                    ToolCall(
                        id=tc["id"],
                        name=tc["function"]["name"],
                        arguments=json.loads(tc["function"].get("arguments") or "{}"),
                    )
                    for tc in (raw.get("tool_calls") or [])
                ]
                msg = Message(role=Role.ASSISTANT, content=raw.get("content"), tool_calls=tool_calls)
                return ChatResponse(message=msg, usage=obj.get("usage", {}), finish_reason=choice.get("finish_reason"))
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                if attempt >= self.max_retries or not is_retryable(e):
                    raise
                await backoff_sleep(attempt, e)
