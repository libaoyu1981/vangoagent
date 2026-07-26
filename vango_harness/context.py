"""RunContext —— 贯穿一切的运行上下文（harness 的"血液"）。

身份在网关一次性建立且可信；LLM 永远碰不到也改不了 identity，
下游 RBAC / 行级隔离(RLS) / 审计 全部依赖它。
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class Identity(BaseModel):
    user_id: str                 # 企业账号 = RBAC 主体
    channel_user_id: str = ""    # 原始渠道 id = 审计留痕
    roles: list[str] = Field(default_factory=list)
    permissions: list[str] = Field(default_factory=list)
    # ★ 数据域属性（键由各项目定义，如 region/dept/密级）—— 喂 RBAC 与 RLS 谓词注入
    attrs: dict = Field(default_factory=dict)


class TenantContext(BaseModel):
    tenant_id: str = "default"
    org_id: str | None = None
    data_scope_version: str | None = None
    source: str = "default"


class RunContext(BaseModel):
    run_id: str
    thread_id: str
    identity: Identity
    request_id: str = ""
    trace_id: str = ""
    channel: str = "http"
    tenant_id: str = "default"   # 多租户基线：组织/隔离边界（由网关从身份注入）；独立部署时塌缩为单租户
    tenant: TenantContext = Field(default_factory=TenantContext)
    project: str = "default"     # 由网关按请求注入；决定 Skill + grounding + 工具集 + RBAC 域
    state: dict = Field(default_factory=dict)  # 中间件可写临时态（意图/槽位/置信度）

    def model_post_init(self, __context) -> None:
        if self.tenant.tenant_id and self.tenant.tenant_id != "default":
            self.tenant_id = self.tenant.tenant_id
        elif self.tenant_id and self.tenant_id != self.tenant.tenant_id:
            source = self.tenant.source if self.tenant.source != "default" else "legacy"
            self.tenant = self.tenant.model_copy(update={"tenant_id": self.tenant_id, "source": source})
