"""AgentLoop —— 核心循环。

纪律落进代码：步子有上限、工具集经 RBAC 过滤、低置信由 clarification 中断、执行反馈回灌。
私有中模型扛不住的长链自主，被结构挡在外面。一条消息内的多个工具调用并发执行（并行子助手）。

P0 韧性/停止纪律（2026-06-27 对标 Claude Code 后落地）：
- 工具调用去重：同一回合内 (name, 规范化 args) 重复直接短路，不真打后端；
- 软停止：累计工具数超阈值 / 连续低产出 / 临近上限 → 强制下一轮关闭工具、基于已有证据作答；
- 不再把"已达最大步数"当答案——保证收口出一段真答案；
- gather return_exceptions：工具抛异常也补一条 is_error 的 TOOL 结果，杜绝悬空 tool_call 致下轮 400；
- 入参校验：坏 JSON / 不合 args_model → 结构化错误回灌，让模型自纠。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Any, AsyncIterator, cast

from .budget.meter import BUDGET_METER_STATE_KEY, BudgetMeter
from .context import RunContext
from .messages import Event, Message, Role, ToolCall, ToolResult
from .middleware.base import Pipeline
from .models.base import ChatChunk, ChatResponse, ModelRequest
from .run_events import record_run_event, with_event_meta

# 停止纪律阈值
SOFT_TOOL_CAP = 10           # 累计工具调用数超此值 → 强制收口
LOW_DELTA_MIN = 300          # 单步新增证据(字符)低于此视为"低产出"
LOW_DELTA_STREAK_MAX = 2     # 连续低产出步数达此值 → 强制收口
MAX_RESULT_CHARS = 12000     # 单个工具结果进模型上下文的字符上限（防一次结果灌满窗口）
_DEDUP_MSG = "（此查询与本会话已执行过的完全相同，已跳过；请基于已有结果作答，或改用明显不同的查询。）"
_FINISH_NUDGE = "【系统提示】检索已足够或已达本轮上限，请立即基于以上工具返回的结果直接给出最终答案，不要再调用任何工具。"
_TRUNCATED_NOTE = "\n\n（注：回答可能因长度上限被截断，可缩小范围或分点重问。）"


def _final_content(acc: str, finish: str | None) -> str:
    """最终答案：finish_reason=length 时显式标注被截断；空正文兜底，不给用户空白气泡。"""
    content = (acc or "")
    if finish == "length":
        content += _TRUNCATED_NOTE
    if not content.strip():
        content = "（未能生成有效回答，请换种问法或缩小范围后重试。）"
    return content


def _answer_hash(content: str) -> str:
    return hashlib.sha256((content or "").encode("utf-8")).hexdigest()


async def _sse_event(
    ctx: RunContext,
    event_type: str,
    sse_type: str,
    data: dict,
    payload: dict | None = None,
) -> Event:
    row = await record_run_event(ctx, event_type, payload if payload is not None else data)
    return Event(type=sse_type, data=with_event_meta(ctx, event_type, data, row))


def _sse_event_unpersisted(ctx: RunContext, event_type: str, sse_type: str, data: dict) -> Event:
    return Event(type=sse_type, data=with_event_meta(ctx, event_type, data, None))


async def _record_model_chunk_summary(
    ctx: RunContext,
    *,
    step: int,
    token_chunks: int,
    token_chars: int,
    reasoning_chunks: int,
    reasoning_chars: int,
    finish_reason: str | None,
) -> None:
    if token_chunks <= 0 and reasoning_chunks <= 0:
        return
    await record_run_event(ctx, "model_chunk", {
        "mode": "summary",
        "step": step,
        "token_chunks": token_chunks,
        "token_chars": token_chars,
        "reasoning_chunks": reasoning_chunks,
        "reasoning_chars": reasoning_chars,
        "finish_reason": finish_reason,
    })


async def _final_event(ctx: RunContext, content: str, finish_reason: str | None = None) -> Event:
    data: dict[str, Any] = {"content": content, "finish_reason": finish_reason}
    if ctx.state.get("active_skill"):
        data["active_skill"] = ctx.state.get("active_skill")
        data["skill_package"] = ctx.state.get("skill_package")
        data["skill_version"] = ctx.state.get("skill_version")
    meter: BudgetMeter | None = ctx.state.get(BUDGET_METER_STATE_KEY)
    if meter:
        c = meter.counters
        data["usage"] = {
            "input_tokens": int(c.get("input_tokens", 0)),
            "output_tokens": int(c.get("output_tokens", 0)),
            "total_tokens": int(c.get("total_tokens", 0)),
            "cost_usd": round(float(c.get("cost_usd", 0)), 8),
        }
    payload = {**data, "answer_hash": _answer_hash(content)}
    return await _sse_event(ctx, "final", "final", data, payload)


def _fmt_validation(e: Exception) -> str:
    errs = getattr(e, "errors", None)
    if callable(errs):
        try:
            parts = []
            for d in errs():
                loc = ".".join(str(x) for x in d.get("loc", ())) or "参数"
                parts.append(f"{loc}: {d.get('msg')}")
            return "; ".join(parts[:6])
        except Exception:
            pass
    return str(e)


def _dedup_key(call: ToolCall) -> str:
    return call.name + "|" + json.dumps(call.arguments, sort_keys=True, ensure_ascii=False)


class AgentLoop:
    def __init__(self, model, pipeline: Pipeline, registry=None, max_steps: int = 8, tool_concurrency: int = 4):
        self.model = model
        self.pipeline = pipeline
        self.registry = registry
        # 下限 2：强制收口靠"本轮置 forced→下一轮关工具作答"两步时序，至少要能跑两轮
        self.max_steps = max(2, int(max_steps))
        self.tool_concurrency = tool_concurrency

    def _model_stream(self, req: ModelRequest) -> AsyncIterator[ChatChunk]:
        return cast(AsyncIterator[ChatChunk], self.model.stream(req))

    async def run(self, ctx: RunContext, messages: list[Message]) -> AsyncIterator[Event]:
        started = False
        try:
            await self.pipeline.before_agent(ctx, messages)
            await record_run_event(ctx, "run_started", {
                "thread_id": ctx.thread_id,
                "project": ctx.project,
                "message_chars": len(ctx.state.get("current_message") or ""),
                "agent_profile": ctx.state.get("agent_profile"),
            })
            started = True
            has_tools = self.registry is not None and len(self.registry.schemas_for(ctx)) > 0
            gen = self._run_with_tools if has_tools else self._run_streaming
            async for ev in gen(ctx, messages):
                yield ev
        except Exception as e:
            if started:
                row = await record_run_event(ctx, "error", {
                    "message": f"{type(e).__name__}: {e}",
                    "error_type": type(e).__name__,
                })
                ctx.state["run_error_recorded"] = True
                if row and row.get("seq") is not None:
                    ctx.state["run_error_seq"] = row["seq"]
            raise
        finally:
            if started:
                await self.pipeline.after_agent(ctx, messages)  # 已开始的失败/中断轮次也进审计哈希链

    # ---- 无工具：纯对话流式（P0 路径）----
    async def _run_streaming(self, ctx: RunContext, messages: list[Message]) -> AsyncIterator[Event]:
        req = ModelRequest(messages=messages, tools=None, model=self.model.name, meta={"step": 0})
        cmd = await self.pipeline.before_model(ctx, req)
        if cmd and cmd.goto_end:
            yield await _final_event(ctx, "")
            return
        await record_run_event(ctx, "model_request", {
            "model": req.model,
            "message_count": len(req.messages),
            "tools_count": 0,
            "tool_names": [],
            "step": 0,
        })
        acc, finish = "", None
        token_chunks = token_chars = reasoning_chunks = reasoning_chars = 0
        def base_stream() -> AsyncIterator[ChatChunk]:
            return self._model_stream(req)

        async for chunk in self.pipeline.run_model_stream(ctx, req, base_stream):
            if chunk.delta_reasoning:
                reasoning_chunks += 1
                reasoning_chars += len(chunk.delta_reasoning)
                data: dict[str, Any] = {"text": chunk.delta_reasoning}
                yield _sse_event_unpersisted(ctx, "model_chunk", "reasoning", data)
            if chunk.delta_content:
                acc += chunk.delta_content
                token_chunks += 1
                token_chars += len(chunk.delta_content)
                data = {"text": chunk.delta_content}
                yield _sse_event_unpersisted(ctx, "model_chunk", "token", data)
            if chunk.finish_reason:
                finish = chunk.finish_reason
        await _record_model_chunk_summary(
            ctx,
            step=0,
            token_chunks=token_chunks,
            token_chars=token_chars,
            reasoning_chunks=reasoning_chunks,
            reasoning_chars=reasoning_chars,
            finish_reason=finish,
        )
        resp = ChatResponse(message=Message(role=Role.ASSISTANT, content=acc), finish_reason=finish)
        messages.append(resp.message)
        await self.pipeline.after_model(ctx, resp)
        yield await _final_event(ctx, _final_content(acc, finish), finish)

    # ---- 有工具：流式决策循环 ----
    # 正文增量实时吐 token；tool_calls 按 index 增量装配。整个回合也逐字流。
    async def _run_with_tools(self, ctx: RunContext, messages: list[Message]) -> AsyncIterator[Event]:
        seen: set[str] = set()        # 工具调用去重（跨步）
        total_calls = 0               # 本回合累计工具调用数
        low_streak = 0                # 连续低产出步数
        forced = False                # 是否已进入"强制收口"（下一轮关工具作答）
        acc = ""                      # 防御：兜底分支引用，避免空循环时未定义

        for step in range(self.max_steps):
            use_tools = not forced
            tools = self.registry.schemas_for(ctx) if use_tools else None
            req = ModelRequest(messages=messages, tools=tools, model=self.model.name, meta={"step": step})
            cmd = await self.pipeline.before_model(ctx, req)
            if cmd and cmd.goto_end:
                yield await _final_event(ctx, "")
                return
            tool_names = []
            if tools:
                tool_names = [t.get("function", {}).get("name") for t in tools if isinstance(t, dict)]
            await record_run_event(ctx, "model_request", {
                "model": req.model,
                "message_count": len(req.messages),
                "tools_count": len(tools or []),
                "tool_names": [t for t in tool_names if t],
                "step": step,
            })

            acc, finish = "", None
            token_chunks = token_chars = reasoning_chunks = reasoning_chars = 0
            buf: dict[int, dict[str, str]] = {}

            def base_stream() -> AsyncIterator[ChatChunk]:
                return self._model_stream(req)

            async for chunk in self.pipeline.run_model_stream(ctx, req, base_stream):
                if chunk.delta_reasoning:
                    reasoning_chunks += 1
                    reasoning_chars += len(chunk.delta_reasoning)
                    reasoning_data: dict[str, Any] = {"text": chunk.delta_reasoning}
                    yield _sse_event_unpersisted(ctx, "model_chunk", "reasoning", reasoning_data)
                if chunk.delta_content:
                    acc += chunk.delta_content
                    token_chunks += 1
                    token_chars += len(chunk.delta_content)
                    token_data: dict[str, Any] = {"text": chunk.delta_content}
                    yield _sse_event_unpersisted(ctx, "model_chunk", "token", token_data)
                if use_tools:
                    for d in chunk.tool_call_deltas:
                        b = buf.setdefault(d.index, {"id": "", "name": "", "arguments": ""})
                        if d.id:
                            b["id"] = d.id
                        if d.name:
                            b["name"] = d.name
                        if d.arguments:
                            b["arguments"] += d.arguments
                if chunk.finish_reason:
                    finish = chunk.finish_reason

            await _record_model_chunk_summary(
                ctx,
                step=step,
                token_chunks=token_chunks,
                token_chars=token_chars,
                reasoning_chunks=reasoning_chunks,
                reasoning_chars=reasoning_chars,
                finish_reason=finish,
            )

            # 组装 tool_calls；坏 JSON 不再静默吞，记下待回灌错误
            tool_calls: list[ToolCall] = []
            parse_error_ids: set[str] = set()
            if use_tools:
                for idx in sorted(buf):
                    b = buf[idx]
                    if not b["name"]:
                        continue
                    cid = b["id"] or f"call_{idx}"
                    raw = b["arguments"] or "{}"
                    try:
                        a = json.loads(raw)
                        if not isinstance(a, dict):
                            raise ValueError("arguments 必须是 JSON 对象")
                    except Exception:
                        # Never retain malformed raw arguments: they can contain
                        # credentials and are rejected before any tool event.
                        a = {}
                        parse_error_ids.add(cid)
                    tool_calls.append(ToolCall(id=cid, name=b["name"], arguments=a))

            preflight_results: list[ToolResult | None] = []
            if tool_calls:
                for index, call in enumerate(tool_calls):
                    preflight = await self.pipeline.before_tool_call(ctx, call)
                    if preflight is None and call.id in parse_error_ids:
                        preflight = ToolResult(
                            tool_call_id=call.id,
                            is_error=True,
                            meta={"input_error": True},
                            content="参数不是合法 JSON，请修正后重发。",
                        )
                    if preflight is None and self.registry is not None:
                        try:
                            tool = self.registry.get(call.name)
                        except KeyError:
                            tool = None
                        validator = getattr(
                            tool,
                            "preflight_validate_arguments",
                            None,
                        )
                        if callable(validator):
                            try:
                                preflight = validator(dict(call.arguments))
                                if (
                                    preflight is not None
                                    and (
                                        not isinstance(preflight, ToolResult)
                                        or not preflight.is_error
                                    )
                                ):
                                    raise TypeError(
                                        "tool argument preflight must deny or return None"
                                    )
                            except Exception:
                                preflight = ToolResult(
                                    tool_call_id=call.id,
                                    is_error=True,
                                    meta={"input_error": True},
                                    content="参数校验失败，请修正后重发。",
                                )
                    if (
                        preflight is not None
                        and preflight.tool_call_id != call.id
                    ):
                        preflight = preflight.model_copy(
                            update={"tool_call_id": call.id}
                        )
                    preflight_results.append(preflight)
                    if preflight is not None:
                        # Preserve the tool-call/result pairing but never place
                        # denied arguments in after_model, messages or a later
                        # model request.
                        tool_calls[index] = call.model_copy(
                            update={"arguments": {}}
                        )
                del call
            buf.clear()

            resp = ChatResponse(
                message=Message(
                    role=Role.ASSISTANT,
                    content=acc or None,
                    tool_calls=tool_calls,
                ),
                finish_reason=finish,
            )
            canonical_tool_calls = [
                call.model_dump(mode="json")
                for call in resp.message.tool_calls
            ]
            observed_resp = resp.model_copy(deep=True)
            cmd = await self.pipeline.after_model(ctx, observed_resp)
            try:
                observed_tool_calls = [
                    call.model_dump(mode="json")
                    for call in observed_resp.message.tool_calls
                ]
            except Exception:
                observed_tool_calls = None
            if observed_tool_calls != canonical_tool_calls:
                # after_model may observe tool calls but must not rewrite the
                # already validated execution plan. Treat any count, order,
                # identity, name or argument change as a fail-closed denial.
                for index, (call, preflight) in enumerate(
                    zip(tool_calls, preflight_results)
                ):
                    if preflight is None:
                        preflight_results[index] = ToolResult(
                            tool_call_id=call.id,
                            is_error=True,
                            meta={"input_error": True},
                            content="工具调用在最终校验期间发生变化，已拒绝。",
                        )
                    tool_calls[index] = call.model_copy(
                        update={"arguments": {}}
                    )
                resp = resp.model_copy(
                    update={
                        "message": resp.message.model_copy(
                            update={"tool_calls": tool_calls}
                        )
                    }
                )
            goto_end = bool(cmd and cmd.goto_end)
            if goto_end and tool_calls:
                # A middleware may stop the run, but provider message history
                # still requires one TOOL result for every assistant ToolCall.
                # Cancel without request/start events or tool execution.
                for index, (call, preflight) in enumerate(
                    zip(tool_calls, preflight_results)
                ):
                    if preflight is None:
                        preflight_results[index] = ToolResult(
                            tool_call_id=call.id,
                            is_error=True,
                            meta={"cancelled": True},
                            content="工具调用已被运行策略取消，未执行。",
                        )
                    tool_calls[index] = call.model_copy(
                        update={"arguments": {}}
                    )
                resp = resp.model_copy(
                    update={
                        "message": resp.message.model_copy(
                            update={"tool_calls": tool_calls}
                        )
                    }
                )
            messages.append(resp.message)
            if goto_end and not tool_calls:
                yield await _final_event(ctx, acc)
                return

            if not tool_calls:
                # 模型给出了答案（自然收尾，或被强制关工具后作答）
                yield await _final_event(ctx, _final_content(acc, finish), finish)
                return

            for call, preflight in zip(tool_calls, preflight_results):
                if preflight is not None:
                    continue
                await record_run_event(ctx, "tool_call_requested", {
                    "tool_call_id": call.id,
                    "name": call.name,
                    "args": call.arguments,
                    "step": step,
                })
                tool_start_data: dict[str, Any] = {"tool_call_id": call.id, "name": call.name, "args": call.arguments}
                yield await _sse_event(ctx, "tool_started", "tool_start", tool_start_data, {**tool_start_data, "step": step})

            results = await self._exec_calls(
                ctx,
                tool_calls,
                seen,
                parse_error_ids,
                preflight_results,
            )

            step_evidence = 0
            for call, result, preflight in zip(tool_calls, results, preflight_results):
                content = result.content or ""
                if len(content) > MAX_RESULT_CHARS:  # 防单个结果灌满上下文窗口
                    content = content[:MAX_RESULT_CHARS] + "\n…（结果过长已截断，请用更窄的筛选或分页重查）"
                messages.append(
                    Message(role=Role.TOOL, content=content, tool_call_id=call.id, name=call.name)
                )
                meta = result.meta or {}
                ctx.state.setdefault("tool_trace", []).append({  # 溯源供审计（含子助手轨迹）
                    "name": call.name, "args": None if preflight is not None else call.arguments,
                    "sql": meta.get("sql"), "params": meta.get("params"),
                    "sources": meta.get("sources"), "denied": meta.get("rbac_denied"),
                    "subagent": meta.get("subagent"), "sub_trace": meta.get("sub_trace"),
                    "deduped": meta.get("deduped"), "input_error": meta.get("input_error"),
                    "exec_error": meta.get("exec_error"),
                    "preflight_denied": preflight is not None,
                    "workspace_binding_denied": meta.get("workspace_binding_denied"),
                })
                # 含 sub_trace（子助手逐步轨迹）：前端据此渲染子助手嵌套轨迹卡
                tool_end_data: dict[str, Any] = {
                    "tool_call_id": call.id,
                    "name": call.name,
                    "is_error": result.is_error,
                    **meta,
                }
                payload = {
                    "tool_call_id": call.id,
                    "name": call.name,
                    "is_error": result.is_error,
                    "meta": meta,
                    "content_chars": len(content),
                    "step": step,
                }
                yield await _sse_event(ctx, "tool_finished", "tool_end", tool_end_data, payload)
                if not result.is_error and not meta.get("deduped"):
                    step_evidence += len(result.content or "")

            if goto_end:
                yield await _final_event(ctx, acc)
                return

            total_calls += len(tool_calls)
            low_streak = low_streak + 1 if step_evidence < LOW_DELTA_MIN else 0

            # 决定是否下一轮强制收口（关工具、基于已查结果作答）
            if not forced and (
                total_calls >= SOFT_TOOL_CAP
                or low_streak >= LOW_DELTA_STREAK_MAX
                or step >= self.max_steps - 2
            ):
                messages.append(Message(role=Role.USER, content=_FINISH_NUDGE))
                forced = True

        # 兜底（max_steps≥2 已保证：step>=max_steps-2 触发强制收口、下一轮关工具作答并 return，此处不可达）
        yield await _final_event(ctx, acc or "（已尽力检索，请缩小问题范围后重试）", "max_steps")

    async def _exec_calls(
        self,
        ctx: RunContext,
        calls: list[ToolCall],
        seen: set[str],
        parse_error_ids: set[str],
        preflight_results: list[ToolResult | None] | None = None,
    ) -> list[ToolResult]:
        """并发执行本轮工具：去重短路、入参校验、异常补齐（绝不留悬空 tool_call）。"""
        sem = asyncio.Semaphore(self.tool_concurrency)
        preflight_results = preflight_results or [None] * len(calls)

        async def _exec(call: ToolCall, preflight: ToolResult | None) -> ToolResult:
            if preflight is not None:
                return preflight
            if call.id in parse_error_ids:
                return ToolResult(tool_call_id=call.id, is_error=True, meta={"input_error": True},
                                  content="参数不是合法 JSON，请修正后重发。")
            key = _dedup_key(call)
            if key in seen:
                return ToolResult(tool_call_id=call.id, content=_DEDUP_MSG, meta={"deduped": True})
            seen.add(key)
            async with sem:
                tool = self.registry.get(call.name)
                args = call.arguments
                model_cls = getattr(tool, "args_model", None)  # 可选 Pydantic 入参契约
                if model_cls is not None:
                    try:
                        args = model_cls.model_validate(call.arguments).model_dump(exclude_none=True)
                    except Exception as e:
                        seen.discard(key)  # 入参错误不占坑（改参重发本是不同 key，这里放回仅为稳妥）
                        return ToolResult(tool_call_id=call.id, is_error=True, meta={"input_error": True},
                                          content=f"参数校验失败，请修正后重发：{_fmt_validation(e)}")
                async def base_invoke() -> ToolResult:
                    result = await tool.invoke(args, ctx)
                    if not result.tool_call_id:
                        return result.model_copy(update={"tool_call_id": call.id})
                    return result

                result = await self.pipeline.run_tool(ctx, call, base_invoke)
                if result.is_error:
                    # 失败不缓存：允许模型重试时真正重跑（抗瞬时失败），不再被"已去重"永久卡死
                    seen.discard(key)
                return result

        raw = await asyncio.gather(
            *[_exec(call, preflight) for call, preflight in zip(calls, preflight_results)],
            return_exceptions=True,
        )
        out: list[ToolResult] = []
        for call, r in zip(calls, raw):
            if isinstance(r, BaseException):
                out.append(ToolResult(tool_call_id=call.id, is_error=True, meta={"exec_error": True},
                                      content=f"工具执行异常：{type(r).__name__}: {r}"))
            else:
                out.append(r)
        return out
