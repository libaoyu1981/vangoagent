"""技能子系统验证：发现 / 斜杠激活 / allowed-tools 收窄 / .skill 安装安全。确定性，不走 GLM。

uv run python scripts/skill_smoke.py
"""
from __future__ import annotations

import asyncio
import io
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from vango_harness.context import Identity, RunContext
from vango_harness.messages import Message, Role
from vango_harness.middleware.context_inject import ContextInjectMiddleware
from vango_harness.middleware.skill_activation import SkillActivationMiddleware
from vango_harness.models.base import ModelRequest
from vango_harness.skills.installer import install_skill_from_archive
from vango_harness.skills.store import SkillStore

RBAC_ALLOWED = ["notice_search", "notice_stats", "notice_report"]  # 模拟 analyst 的 RBAC 结果


async def scenario(store, default, user_msg):
    mw = SkillActivationMiddleware(store, default)
    ci = ContextInjectMiddleware("BASE")
    ctx = RunContext(run_id="x", thread_id="x", identity=Identity(user_id="bob"))
    ctx.state["allowed_tools"] = list(RBAC_ALLOWED)
    messages = [Message(role=Role.USER, content=user_msg)]
    await mw.before_agent(ctx, messages)
    req = ModelRequest(messages=list(messages), tools=None)
    await ci.before_model(ctx, req)
    sysmsg = req.messages[0].content if req.messages and req.messages[0].role == Role.SYSTEM else ""
    print(f"  输入={user_msg!r}")
    print(f"  → active={ctx.state.get('active_skill')}  allowed_tools={ctx.state.get('allowed_tools')}")
    print(f"  → 剥离后消息={messages[0].content!r}")
    print(f"  → system 注入了技能正文? {'notice_report' in sysmsg and ctx.state.get('active_skill') in sysmsg}")


async def main():
    store = SkillStore([str(ROOT / "skills")]).discover()
    print("=== 发现技能 ===")
    for s in store.list():
        print(f"  - {s.name}: allowed-tools={s.allowed_tools}  «{s.description[:30]}…»")

    print("\n=== 默认技能 biao-assistant（三工具全开）===")
    await scenario(store, "biao-assistant", "新疆有多少招标")

    print("\n=== 斜杠 /biao-brief（应收窄到 report+stats，剥离命令）===")
    await scenario(store, "biao-assistant", "/biao-brief 陕西建筑行业")

    print("\n=== .skill 安装安全 ===")
    good = ROOT / "scripts" / "_biao-brief.skill"
    with zipfile.ZipFile(good, "w") as z:
        z.write(ROOT / "skills" / "biao-brief" / "SKILL.md", "biao-brief/SKILL.md")
    sk = install_skill_from_archive(str(good), str(ROOT / "skills"))
    print(f"  正常包安装: {sk.name} → {Path(sk.path).relative_to(ROOT)}")

    evil = ROOT / "scripts" / "_evil.skill"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("../../evil.txt", "pwned")
        z.writestr("SKILL.md", "---\nname: evil\ndescription: x\n---\nbody")
    try:
        install_skill_from_archive(str(evil), str(ROOT / "skills"))
        print("  路径穿越包: 安全失败！未拦截")
    except ValueError as e:
        print(f"  路径穿越包: 已拦截 ✓（{e}）")


if __name__ == "__main__":
    asyncio.run(main())
