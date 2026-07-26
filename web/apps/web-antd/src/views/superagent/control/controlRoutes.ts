import type { ControlView } from './controlLabels';

import { CONTROL_VIEWS } from './controlLabels';

export type ControlSectionKey = 'assets' | 'cockpit' | 'governance' | 'knowledge';

type ControlSection = {
  desc: string;
  icon: string;
  key: ControlSectionKey;
  label: string;
  views: ControlView[];
};

type ControlRouteRecord = {
  meta: {
    controlSection: ControlSectionKey;
    controlView: ControlView;
    title: string;
  };
  name: string;
  pathSuffix: string;
};

const CONTROL_VIEW_SECTION: Record<ControlView, ControlSectionKey> = {
  approvals: 'governance',
  automation: 'governance',
  budget: 'governance',
  config: 'governance',
  doctor: 'cockpit',
  im: 'governance',
  mcp: 'assets',
  memory: 'knowledge',
  models: 'assets',
  ops: 'cockpit',
  overview: 'cockpit',
  profiles: 'assets',
  rag: 'knowledge',
  runs: 'cockpit',
  secrets: 'governance',
  skills: 'assets',
  tools: 'assets',
};

const CONTROL_VIEW_PATH: Record<ControlView, string> = {
  approvals: 'governance/approvals',
  automation: 'governance/automation',
  budget: 'governance/budget',
  config: 'governance/config',
  doctor: 'cockpit/doctor',
  im: 'governance/im',
  mcp: 'assets/mcp',
  memory: 'knowledge/memory',
  models: 'assets/models',
  ops: 'cockpit/ops',
  overview: 'overview',
  profiles: 'assets/profiles',
  rag: 'knowledge/rag',
  runs: 'cockpit/runs',
  secrets: 'governance/secrets',
  skills: 'assets/skills',
  tools: 'assets/tools',
};

export const CONTROL_SECTIONS: ControlSection[] = [
  {
    key: 'cockpit',
    label: '驾驶舱',
    icon: 'lucide:gauge-circle',
    desc: '生产态势、风险入口和排障入口',
    views: ['overview', 'doctor', 'runs', 'ops'],
  },
  {
    key: 'governance',
    label: '治理',
    icon: 'lucide:shield-check',
    desc: '受治理动作、熔断、凭据和入口生命周期',
    views: ['approvals', 'budget', 'secrets', 'config', 'automation', 'im'],
  },
  {
    key: 'assets',
    label: '运行资产',
    icon: 'lucide:boxes',
    desc: '运行时能力和资产边界',
    views: ['profiles', 'tools', 'mcp', 'skills', 'models'],
  },
  {
    key: 'knowledge',
    label: '知识与记忆',
    icon: 'lucide:database-zap',
    desc: '知识库、数据域和长期记忆注入边界',
    views: ['rag', 'memory'],
  },
];

export const CONTROL_ROUTE_RECORDS: ControlRouteRecord[] = CONTROL_VIEWS.map((view) => ({
  name: `SuperAgentControl${view.key.charAt(0).toUpperCase()}${view.key.slice(1)}`,
  pathSuffix: CONTROL_VIEW_PATH[view.key],
  meta: {
    controlSection: CONTROL_VIEW_SECTION[view.key],
    controlView: view.key,
    title: `VangoAgent 控制台 - ${view.label}`,
  },
}));

export function controlSectionForView(view: ControlView) {
  return CONTROL_VIEW_SECTION[view];
}

export function controlViewPath(basePath: string, view: ControlView) {
  return `${basePath}/${CONTROL_VIEW_PATH[view]}`;
}

export function controlViewFromRoute(
  sectionParam: unknown,
  viewParam: unknown,
): ControlView | undefined {
  const section = Array.isArray(sectionParam) ? sectionParam[0] : sectionParam;
  const view = Array.isArray(viewParam) ? viewParam[0] : viewParam;
  if (typeof section === 'string' && typeof view === 'string') {
    const match = CONTROL_VIEWS.find((item) => CONTROL_VIEW_PATH[item.key] === `${section}/${view}`);
    return match?.key;
  }
  if (typeof view === 'string') {
    const match = CONTROL_VIEWS.find((item) => CONTROL_VIEW_PATH[item.key] === view);
    return match?.key;
  }
  return undefined;
}

export function controlViewNavItem(view: ControlView) {
  return CONTROL_VIEWS.find((item) => item.key === view);
}
