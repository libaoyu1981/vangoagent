from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Iterable

from app.gateway.permission_catalog import AGENT_PERMISSION_CATALOG, AgentPermission
from app.gateway.tool_catalog import permission_codes_for_project, tool_names_for_permissions
from app.projects.base import Project
from app.rag.knowledge_registry import profile_knowledge_ids_from_config

logger = logging.getLogger(__name__)

_KNOWN_PERMISSION_CODES = frozenset(item.code for item in AGENT_PERMISSION_CATALOG)


_DEFAULT_NAMES = {
    "biao": "标讯助手",
    "yanchang": "延长物流助手",
    "jianyan": "佰美基因 | 智慧检验",
    "baixingle": "百姓乐大药房 | 智慧经营",
    "crm": "客户营销",
    "erp": "企业资源计划",
    "mall": "电商运营",
}

_DEFAULT_DESCRIPTIONS = {
    "biao": "面向招投标公告检索、统计、预算口径和市场简报的业务 Agent。",
    "yanchang": "面向延长物流磅单统计、运输计划查询与计划下达的业务 Agent。",
    "jianyan": "面向医学检验经营分析、数据质量体检、经营看板、价格稽核和业务对账的业务 Agent。",
    "baixingle": "面向百姓乐大药房经营分析、近效期预警、医保政策、配送、平台报表、涨价和绩效分析的业务 Agent。",
    "crm": "面向传统行业客户全生命周期经营，覆盖线索转化、客户分层、商机合同、回款和销售跟进的业务 Agent。",
    "erp": "面向传统行业企业资源计划，覆盖采购、销售、库存、供应商、客户和存货价值分析的业务 Agent。",
    "mall": "面向传统行业电商运营，覆盖交易 GMV、商品库存、会员增长、售后退款和流量转化的业务 Agent。",
}

_DEFAULT_PERSONAS = {
    "biao": "你是标讯业务助手，优先基于标讯库、预算索引和来源链接作答，结果需要说明数据范围和来源。",
    "yanchang": "你是延长物流业务助手，优先围绕磅单、运输计划和生产物流口径作答，写入类操作必须谨慎确认当前用户意图。",
    "jianyan": "你是佰美基因智慧检验助手，优先使用 jianyan-analysis skill 的确定性分析脚本输出经营分析结论。",
    "baixingle": "你是百姓乐大药房智慧经营助手，优先使用已迁移的 arkClaw/OpenClaw skills 完成药店经营分析，脚本结果优先于推测。",
    "crm": "你是客户营销助手，优先调用 crm_marketing_analyze 对 CRM 线索、客户、商机、合同、回款和跟进数据做只读分析，结论必须标注统计口径。",
    "erp": "你是企业资源计划助手，优先调用 erp_resource_analyze 对 ERP 采购、销售、库存和往来伙伴数据做只读分析，结论必须标注统计口径。",
    "mall": "你是电商运营助手，优先调用 mall_operation_analyze 对商城交易、商品、会员、售后和流量数据做只读分析，金额需说明已从分换算为元。",
}


@dataclass(frozen=True)
class AgentProfile:
    key: str
    name: str
    project_code: str
    description: str
    persona: str
    default_model: str
    default_embedding: str  # 预留：Phase 2 安全 RAG 索引/检索接入前，运行时暂未消费
    default_skill: str
    permission_codes: tuple[str, ...]
    tool_names: tuple[str, ...]
    knowledge_ids: tuple[str, ...]
    data_domains: tuple[str, ...]
    enabled: bool = True
    source: str = "builtin"

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "name": self.name,
            "project_code": self.project_code,
            "description": self.description,
            "persona": self.persona,
            "default_model": self.default_model,
            "default_embedding": self.default_embedding,
            "default_skill": self.default_skill,
            "permission_codes": list(self.permission_codes),
            "tool_names": list(self.tool_names),
            "knowledge_ids": list(self.knowledge_ids),
            "data_domains": list(self.data_domains),
            "enabled": self.enabled,
            "source": self.source,
            "permissions_are_grants": False,
        }


def _as_tuple(value) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(str(v) for v in value if v is not None)


def _truthy(value) -> bool:
    """空/缺省 → True（默认启用）；只有显式假值字符串才算 False，避免覆盖文件留空把 profile 误禁用。"""
    if value is None:
        return True
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if not text:
        return True
    return text not in {"0", "false", "no", "off"}


def _resolve_permission_codes(project_key: str, override_value) -> tuple[str, ...]:
    """解析 profile 的 permission_codes：无覆盖→项目默认；有覆盖→对目录校验，过滤未知码并告警。

    覆盖里的未知码会被丢弃并 log.warning（不静默吞掉）；若覆盖全部无效，回退项目默认权限，
    避免静默产出一个无工具、无数据域的 profile。
    """
    override_codes = _as_tuple(override_value)
    if not override_codes:
        return permission_codes_for_project(project_key, include_system=True)
    unknown = [c for c in override_codes if c not in _KNOWN_PERMISSION_CODES]
    if unknown:
        logger.warning(
            "agent_profile %s: 忽略不在 AGENT_PERMISSION_CATALOG 的 permission_codes %s",
            project_key, unknown,
        )
    valid = tuple(c for c in override_codes if c in _KNOWN_PERMISSION_CODES)
    if not valid:
        logger.warning(
            "agent_profile %s: 覆盖的 permission_codes 全部无效，回退项目默认权限", project_key,
        )
        return permission_codes_for_project(project_key, include_system=True)
    return valid


def _data_domains(permission_codes: Iterable[str], catalog: Iterable[AgentPermission]) -> tuple[str, ...]:
    wanted = set(permission_codes)
    domains: list[str] = []
    for item in catalog:
        if item.code not in wanted:
            continue
        for domain in item.data_domains:
            if domain not in domains:
                domains.append(domain)
    return tuple(domains)


def build_agent_profiles(projects: Iterable[Project], config: dict) -> dict[str, AgentProfile]:
    profile_cfg = config.get("agent_profiles") or {}
    profiles: dict[str, AgentProfile] = {}
    default_model = str(config.get("default_model") or "")
    default_embedding = str(config.get("default_embedding") or "")

    for project in projects:
        override = profile_cfg.get(project.key) or {}
        key = str(override.get("key") or project.key)
        permission_codes = _resolve_permission_codes(project.key, override.get("permission_codes"))
        explicit_knowledge_ids = _as_tuple(override.get("knowledge_ids"))
        default_knowledge_ids = profile_knowledge_ids_from_config(config, project=project.key, profile_key=key)
        profile = AgentProfile(
            key=key,
            name=str(override.get("name") or _DEFAULT_NAMES.get(project.key, project.key)),
            project_code=str(override.get("project_code") or project.key),
            description=str(override.get("description") or _DEFAULT_DESCRIPTIONS.get(project.key, "")),
            persona=str(override.get("persona") or _DEFAULT_PERSONAS.get(project.key, "")),
            default_model=str(override.get("default_model") or default_model),
            default_embedding=str(override.get("default_embedding") or default_embedding),
            default_skill=str(override.get("default_skill") or project.default_skill),
            permission_codes=permission_codes,
            tool_names=tool_names_for_permissions(permission_codes),
            knowledge_ids=explicit_knowledge_ids or default_knowledge_ids,
            data_domains=_data_domains(permission_codes, AGENT_PERMISSION_CATALOG),
            enabled=_truthy(override.get("enabled", True)),
            source="config" if override else "builtin",
        )
        profiles[profile.key] = profile

    return profiles


def list_agent_profiles(profiles: dict[str, AgentProfile], *, include_disabled: bool = True) -> list[dict]:
    rows = sorted(profiles.values(), key=lambda p: (p.project_code, p.key))
    return [p.to_dict() for p in rows if include_disabled or p.enabled]


def get_agent_profile(profiles: dict[str, AgentProfile], key: str | None) -> AgentProfile | None:
    if not key:
        return None
    profile = profiles.get(key)
    if profile and profile.enabled:
        return profile
    return None
