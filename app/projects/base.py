"""Project 束抽象 + 注册表 + 解析器（host 组合层）。

一个 Project 把"某项目特有的一切"收在一处：数据工具、默认技能、子助手提示、意图词表、
MCP 数据域键（RLS 已在各项目自己的 rls 模块）。网关组合根按【按请求解析到的 project】装配 loop，
不再硬编码任何业务项目 —— 加新项目 = 新增一个 Project 实现并注册一行，不动 vango_harness、不改组合逻辑。

多项目同进程：所有项目的工具进同一 registry，RBAC 以 ctx.project 为域(dom)做请求级门控
（biao 用户只见 biao 工具，huajin 用户只见 huajin 工具）。工具名需跨项目唯一（biao 用 notice_*、huajin 用 prod_* 等）。
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class Project(Protocol):
    key: str                      # RBAC 域 / 记忆&会话命名空间 / 审计标签
    default_skill: str            # 常驻激活技能名
    sub_prompt: str               # 子助手系统提示
    intent_keywords: dict         # 意图打标词表（仅审计用）
    intent_default: str
    mcp_rls_attrs: tuple          # MCP 路径下从可信身份注入的数据域键（如 region_scope/dept_id）

    def build_tools(self) -> list: ...   # 构建该项目数据工具实例列表（host 放进 lead+sub registry）


class ProjectRegistry:
    """key -> Project。host 启动时注册所有项目；按请求解析取用。"""

    def __init__(self, default_key: str = ""):
        self._projects: dict[str, Project] = {}
        self.default_key = default_key

    def register(self, project: Project) -> None:
        self._projects[project.key] = project

    def get(self, key: str | None) -> Project | None:
        return self._projects.get(key) if key else None

    def all(self) -> list[Project]:
        return list(self._projects.values())

    def resolve(self, requested: str | None = None) -> Project | None:
        """解析本请求的项目：显式请求(header/身份路由)优先且必须已注册；否则回退默认。

        现阶段只注册 biao，requested 一般为空 → 默认。加项目后在此接入
        header(X-Vango-Project)/部门→项目 的真实路由（调用方已把 header 传进来）。
        """
        if requested and requested in self._projects:
            return self._projects[requested]
        return self._projects.get(self.default_key)
