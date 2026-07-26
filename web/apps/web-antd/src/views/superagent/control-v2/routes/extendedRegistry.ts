import type { Component } from 'vue';

/**
 * P2x-R0 项目级扩展视图注册表(control-v2 本地权威)。
 *
 * 这些视图对应 gated 批次 P23–P26,后端均无已挂载 HTTP 读端点(见 sprint-67 §1.2/§4),
 * 因此保持 R0 证明形态:只接路由/导航,数据区块显式 no_telemetry/unsupported。
 *
 * 不进 controlLabels 的 17 视图闭合联合:此处定义独立键类型 ControlV2ExtendedView,
 * 由 buildControlV2Routes() additive 追加为项目控制台壳的子路由,name 由本注册表单一权威生成,
 * loader 一律惰性,且不引入旧控制台单体(legacy index)。
 */
export type ControlV2ExtendedSectionKey = 'evaluate' | 'observe' | 'release';

export type ControlV2ExtendedView =
  | 'alerts'
  | 'canary'
  | 'datasets'
  | 'deployments'
  | 'endpoints'
  | 'experiments'
  | 'online-evaluators'
  | 'recovery';

type RouteLoader = () => Promise<Component>;

interface ExtendedViewSpec {
  desc: string;
  key: ControlV2ExtendedView;
  loader: RouteLoader;
  /** 等待的前置批次,如实标注 R0 形态所依赖的后端批次 */
  pendingBatch: string;
  title: string;
}

interface ExtendedSectionSpec {
  desc: string;
  key: ControlV2ExtendedSectionKey;
  label: string;
  views: ExtendedViewSpec[];
}

export interface ControlV2ExtendedRouteRecord {
  loader: RouteLoader;
  meta: {
    controlV2Extended: true;
    desc: string;
    extendedSection: ControlV2ExtendedSectionKey;
    extendedView: ControlV2ExtendedView;
    pendingBatch: string;
    title: string;
  };
  name: string;
  pathSuffix: string;
}

function pascalCase(value: string) {
  return value
    .split('-')
    .filter(Boolean)
    .map((token) => token.charAt(0).toUpperCase() + token.slice(1))
    .join('');
}

// 路由 name 单一权威:SuperAgentControl<Section><View>,禁止在其它文件手拼。
function routeName(section: ControlV2ExtendedSectionKey, view: ControlV2ExtendedView) {
  return `SuperAgentControl${pascalCase(section)}${pascalCase(view)}`;
}

const EXTENDED_SECTIONS: ExtendedSectionSpec[] = [
  {
    key: 'observe',
    label: '观测',
    desc: '生产告警、事件下钻与失败 Span 闭环(等待 P23 接入)',
    views: [
      {
        key: 'alerts',
        title: '告警 / 事件',
        desc: '只读呈现告警规则评估、事件下钻与通知回执边界;本批不接入生产告警评估、真实通知或自动处置。',
        pendingBatch: 'P23',
        loader: () => import('../views/project/observe/AlertsView.vue'),
      },
    ],
  },
  {
    key: 'evaluate',
    label: '评测',
    desc: '数据集、实验与在线评测证据(等待 P24 接入)',
    views: [
      {
        key: 'datasets',
        title: '数据集',
        desc: '只读呈现数据集与样例的稳定 ID、版本、来源与分级;原始内容不在此渲染,标注写入未开放。',
        pendingBatch: 'P24',
        loader: () => import('../views/project/evaluate/DatasetsView.vue'),
      },
      {
        key: 'experiments',
        title: '实验',
        desc: '只读呈现候选/基线 Revision 与数据集、评测器版本的绑定;生产采样与 Release Gate 强制未开放。',
        pendingBatch: 'P24',
        loader: () => import('../views/project/evaluate/ExperimentsView.vue'),
      },
      {
        key: 'online-evaluators',
        title: '在线评测',
        desc: '只读呈现在线评测预算与 Release Gate 决策输入;在线 judge runtime、生产采样与 Gate 强制默认关闭。',
        pendingBatch: 'P24',
        loader: () => import('../views/project/evaluate/OnlineEvaluatorsView.vue'),
      },
    ],
  },
  {
    key: 'release',
    label: '发布',
    desc: '发布基线、Endpoint、金丝雀与恢复(等待 P25/P26 接入)',
    views: [
      {
        key: 'deployments',
        title: '部署',
        desc: '只读呈现不可变 Revision 与部署清单边界;control_v2_release 默认关,生产切换未开放。',
        pendingBatch: 'P25',
        loader: () => import('../views/project/release/DeploymentsView.vue'),
      },
      {
        key: 'endpoints',
        title: 'Endpoint',
        desc: '只读呈现稳定 Endpoint 与版本化流量策略边界;生产流量与指针回滚语义未开放。',
        pendingBatch: 'P25',
        loader: () => import('../views/project/release/EndpointsView.vue'),
      },
      {
        key: 'canary',
        title: '金丝雀',
        desc: '只读呈现金丝雀、影子与晋升边界;control_v2_release 消费与生产金丝雀未开放。',
        pendingBatch: 'P26',
        loader: () => import('../views/project/release/CanaryView.vue'),
      },
      {
        key: 'recovery',
        title: '恢复',
        desc: '只读呈现流量回滚、Effect Journal、补偿与恢复校验边界;指针回滚不逆转外部副作用,关单需校验通过。',
        pendingBatch: 'P26',
        loader: () => import('../views/project/release/RecoveryView.vue'),
      },
    ],
  },
];

export const CONTROL_V2_EXTENDED_ROUTE_RECORDS: ControlV2ExtendedRouteRecord[] =
  EXTENDED_SECTIONS.flatMap((section) =>
    section.views.map((view) => ({
      loader: view.loader,
      meta: {
        controlV2Extended: true as const,
        desc: view.desc,
        extendedSection: section.key,
        extendedView: view.key,
        pendingBatch: view.pendingBatch,
        title: view.title,
      },
      name: routeName(section.key, view.key),
      pathSuffix: `${section.key}/${view.key}`,
    })),
  );

export interface ControlV2ExtendedNavSection {
  desc: string;
  key: ControlV2ExtendedSectionKey;
  label: string;
  views: { key: ControlV2ExtendedView; name: string; title: string }[];
}

// 导航分区渲染用:link 走 registry 生成的 route name,禁止手拼。
export const CONTROL_V2_EXTENDED_NAV_SECTIONS: ControlV2ExtendedNavSection[] =
  EXTENDED_SECTIONS.map((section) => ({
    desc: section.desc,
    key: section.key,
    label: section.label,
    views: section.views.map((view) => ({
      key: view.key,
      name: routeName(section.key, view.key),
      title: view.title,
    })),
  }));

export const CONTROL_V2_EXTENDED_VIEWS: ControlV2ExtendedView[] =
  CONTROL_V2_EXTENDED_ROUTE_RECORDS.map((record) => record.meta.extendedView);
