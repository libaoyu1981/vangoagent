import type { Component } from 'vue';

import type { ControlView } from '../../control/controlLabels';

type RouteLoader = () => Promise<Component>;

const genericReadOnlyLoader: RouteLoader = () => import('../views/project/generic/GenericReadOnlyDataView.vue');

const routeLoaders: Record<ControlView, RouteLoader> = {
  approvals: genericReadOnlyLoader,
  automation: genericReadOnlyLoader,
  budget: genericReadOnlyLoader,
  config: genericReadOnlyLoader,
  doctor: genericReadOnlyLoader,
  im: genericReadOnlyLoader,
  mcp: genericReadOnlyLoader,
  overview: () => import('../views/project/overview/OverviewView.vue'),
  models: genericReadOnlyLoader,
  ops: genericReadOnlyLoader,
  profiles: genericReadOnlyLoader,
  rag: () => import('../views/project/knowledge/RagView.vue'),
  secrets: genericReadOnlyLoader,
  skills: genericReadOnlyLoader,
  tools: genericReadOnlyLoader,
  memory: () => import('../views/project/memory/MemoryView.vue'),
  runs: () => import('../views/project/runs/RunsView.vue'),
};

export const CONTROL_V2_CONNECTED_READONLY_ROUTES = Object.freeze(
  Object.keys(routeLoaders) as ControlView[],
);

export const CONTROL_V2_FIRST_READONLY_ROUTES = Object.freeze(
  ['overview', 'memory', 'rag', 'runs'] satisfies ControlView[],
);

export function controlV2LazyRoute(view: ControlView): RouteLoader {
  return routeLoaders[view];
}
