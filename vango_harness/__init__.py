"""vango_harness —— 框架中立、可独立发布的 Agent Harness 核心。

纪律：本包不依赖任何具体业务、不反向依赖 app。对外暴露的稳定接口：
  - messages / context / command  数据契约
  - models.base.ChatModel         模型协议（信创期新增 provider 不动上层）
  - tools.base.Tool               工具协议（能力以 MCP 形式接入）
  - middleware.base.Middleware    中间件契约（横切：RBAC/审计/护栏…）
  - loop.AgentLoop                核心循环
"""

__version__ = "0.0.1"
