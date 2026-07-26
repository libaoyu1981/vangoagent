"""冒烟测试：不起服务，直接把一个 prompt 过一遍 AgentLoop，验证 GLM-5.2 流式打通。

用法：
  uv run python scripts/smoke.py            # 或： python scripts/smoke.py
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vango_harness.config import load_config
from vango_harness.context import Identity, RunContext
from vango_harness.loop import AgentLoop
from vango_harness.messages import Message, Role
from vango_harness.middleware.audit import AuditMiddleware
from vango_harness.middleware.base import Pipeline
from vango_harness.middleware.context_inject import ContextInjectMiddleware
from vango_harness.models.registry import get_model, init_models


async def main(prompt: str) -> None:
    cfg = load_config(Path(__file__).resolve().parent.parent / "config.yaml")
    init_models(cfg)
    model = get_model(cfg["default_model"])
    pipeline = Pipeline([ContextInjectMiddleware("你是 Vango 标讯助手，回答简洁有据。"), AuditMiddleware()])
    loop = AgentLoop(model, pipeline)

    ctx = RunContext(
        run_id=str(uuid.uuid4()),
        thread_id=str(uuid.uuid4()),
        identity=Identity(user_id="smoke", channel_user_id="smoke", roles=["tester"]),
    )
    print(f">>> {prompt}\n")
    async for ev in loop.run(ctx, [Message(role=Role.USER, content=prompt)]):
        if ev.type == "token":
            print(ev.data.get("text", ""), end="", flush=True)
        elif ev.type == "final":
            print("\n\n[done]")


if __name__ == "__main__":
    q = " ".join(sys.argv[1:]) or "用一句话介绍你自己。"
    asyncio.run(main(q))
