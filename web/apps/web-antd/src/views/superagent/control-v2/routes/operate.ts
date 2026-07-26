import type { Component } from 'vue';
import type { RouteRecordRaw } from 'vue-router';

/**
 * P2x-R0 平台 Operate 路由注册表(control-v2 本地权威)。
 *
 * 独立于项目控制台壳:平台聚合(P27–P30)绝不混入项目页。
 * 全部 gated,后端无已挂载 HTTP 读端点(见 sprint-67 §1.2/§4),保持 R0 证明形态:
 * 只接路由/导航,平台字段显式 no_telemetry/unsupported。name 由本注册表单一权威生成,
 * loader 一律惰性,且不引入旧控制台单体(legacy index)。
 */
export type ControlV2OperateSectionKey = 'governance' | 'platform' | 'reliability';

export type ControlV2OperateView =
  | 'admin'
  | 'compliance'
  | 'cost'
  | 'fleet'
  | 'overview'
  | 'resilience'
  | 'rollout';

type RouteLoader = () => Promise<Component>;
type ControlV2BaseMeta = NonNullable<RouteRecordRaw['meta']>;

export const CONTROL_V2_OPERATE_SINGLE_TAB_KEY = 'superagent-operate-v2';

interface OperateViewSpec {
  desc: string;
  key: ControlV2OperateView;
  loader: RouteLoader;
  pendingBatch: string;
  title: string;
}

interface OperateSectionSpec {
  desc: string;
  key: ControlV2OperateSectionKey;
  label: string;
  views: OperateViewSpec[];
}

function pascalCase(value: string) {
  return value
    .split('-')
    .filter(Boolean)
    .map((token) => token.charAt(0).toUpperCase() + token.slice(1))
    .join('');
}

// 路由 name 单一权威:SuperAgentOperate<View>,禁止在其它文件手拼。
function operateRouteName(view: ControlV2OperateView) {
  return `SuperAgentOperate${pascalCase(view)}`;
}

const OPERATE_SECTIONS: OperateSectionSpec[] = [
  {
    key: 'platform',
    label: '平台运营',
    desc: '平台总览、Fleet/Assets 与 Cost/Quota(P27,等待接入)',
    views: [
      {
        key: 'overview',
        title: '平台总览',
        desc: 'partial / stale / no_telemetry 为显式状态,不作 0 或绿色;平台聚合不回流项目页。',
        pendingBatch: 'P27',
        loader: () => import('../../operate/OverviewView.vue'),
      },
      {
        key: 'fleet',
        title: 'Fleet & Assets',
        desc: '私有 provider ID、SecretRef、内部 endpoint 与私有数据集/文档/索引 ID 均脱敏;平台字段无可信取数。',
        pendingBatch: 'P27',
        loader: () => import('../../operate/FleetAssetsView.vue'),
      },
      {
        key: 'cost',
        title: 'Cost & Quota',
        desc: 'Cost/Quota 在 P20 用量权威开关单独批准前为非权威;平台字段按 no_telemetry 呈现。',
        pendingBatch: 'P27',
        loader: () => import('../../operate/CostQuotaView.vue'),
      },
    ],
  },
  {
    key: 'governance',
    label: '身份与合规',
    desc: '身份/Admin 与合规态势(P28,等待接入)',
    views: [
      {
        key: 'admin',
        title: '身份 / Admin',
        desc: '项目/成员/组/角色能力包、服务账号与 workload 身份仅元数据;token 永不展示,凭据/备份密钥隐藏。',
        pendingBatch: 'P28',
        loader: () => import('../views/operate/admin/AdminIdentityView.vue'),
      },
      {
        key: 'compliance',
        title: '合规态势',
        desc: '上游能力缺失显式呈现为 gap/unsupported,绝不显示为绿色;reveal/export、policy enforce、delete/restore 均关闭。',
        pendingBatch: 'P28',
        loader: () => import('../views/operate/admin/CompliancePostureView.vue'),
      },
    ],
  },
  {
    key: 'reliability',
    label: '韧性与发布',
    desc: '韧性/HA/DR 与企业化 Rollout(P29/P30,等待接入)',
    views: [
      {
        key: 'resilience',
        title: '韧性 / HA / DR',
        desc: 'P29 仅为 ADR、状态清册与隔离故障实验证明;无生产副本/流量变更、无真实 failover/restore,非 Enterprise-ready。',
        pendingBatch: 'P29',
        loader: () => import('../views/operate/resilience/ResilienceHaDrView.vue'),
      },
      {
        key: 'rollout',
        title: '企业化 Rollout',
        desc: 'P08_ENTERPRISE_GATE 仍阻断:无 GA cohort、无 90 天计时、无 legacy 删除,不采集 prompt/正文/PII。',
        pendingBatch: 'P30',
        loader: () => import('../views/operate/rollout/EnterpriseRolloutView.vue'),
      },
    ],
  },
];

export interface ControlV2OperateNavSection {
  desc: string;
  key: ControlV2OperateSectionKey;
  label: string;
  views: { key: ControlV2OperateView; name: string; title: string }[];
}

export const CONTROL_V2_OPERATE_NAV_SECTIONS: ControlV2OperateNavSection[] =
  OPERATE_SECTIONS.map((section) => ({
    desc: section.desc,
    key: section.key,
    label: section.label,
    views: section.views.map((view) => ({
      key: view.key,
      name: operateRouteName(view.key),
      title: view.title,
    })),
  }));

export const CONTROL_V2_OPERATE_VIEWS: ControlV2OperateView[] = OPERATE_SECTIONS.flatMap(
  (section) => section.views.map((view) => view.key),
);

const OPERATE_DEFAULT_VIEW: ControlV2OperateView = 'overview';

export function buildControlV2OperateRoutes(
  basePath: string,
  baseMeta: ControlV2BaseMeta,
): RouteRecordRaw[] {
  const children: RouteRecordRaw[] = OPERATE_SECTIONS.flatMap((section) =>
    section.views.map((view) => ({
      path: view.key,
      name: operateRouteName(view.key),
      component: view.loader,
      meta: {
        ...baseMeta,
        controlV2Operate: true,
        desc: view.desc,
        operateSection: section.key,
        operateView: view.key,
        pendingBatch: view.pendingBatch,
        singleTabKey: CONTROL_V2_OPERATE_SINGLE_TAB_KEY,
        title: view.title,
      },
    })),
  );
  return [
    {
      path: basePath,
      name: 'SuperAgentOperate',
      component: () => import('../views/operate/OperateShell.vue'),
      redirect: `${basePath}/${OPERATE_DEFAULT_VIEW}`,
      meta: {
        ...baseMeta,
        singleTabKey: CONTROL_V2_OPERATE_SINGLE_TAB_KEY,
      },
      children,
    },
  ];
}
