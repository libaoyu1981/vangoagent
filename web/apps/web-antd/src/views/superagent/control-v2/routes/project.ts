import type { RouteRecordRaw } from 'vue-router';

import { CONTROL_ROUTE_RECORDS } from '../../control/controlRoutes';
import { CONTROL_V2_EXTENDED_ROUTE_RECORDS } from './extendedRegistry';
import { controlV2LazyRoute } from './routeRegistry';

type ControlV2BaseMeta = NonNullable<RouteRecordRaw['meta']>;

export const CONTROL_V2_SINGLE_TAB_KEY = 'superagent-control-v2';

export function buildControlV2Routes(
  basePath: string,
  baseMeta: ControlV2BaseMeta,
): RouteRecordRaw[] {
  const coreChildren: RouteRecordRaw[] = CONTROL_ROUTE_RECORDS.map((item) => ({
    path: item.pathSuffix,
    name: item.name,
    component: controlV2LazyRoute(item.meta.controlView),
    meta: {
      ...baseMeta,
      ...item.meta,
      controlV2: true,
      singleTabKey: CONTROL_V2_SINGLE_TAB_KEY,
    },
  }));
  // P2x-R0:observe/evaluate/release 扩展视图 additive 追加,复用同一 singleTabKey 合并页签。
  const extendedChildren: RouteRecordRaw[] = CONTROL_V2_EXTENDED_ROUTE_RECORDS.map(
    (item) => ({
      path: item.pathSuffix,
      name: item.name,
      component: item.loader,
      meta: {
        ...baseMeta,
        ...item.meta,
        controlV2: true,
        singleTabKey: CONTROL_V2_SINGLE_TAB_KEY,
      },
    }),
  );
  return [
    {
      path: basePath,
      name: 'SuperAgentControl',
      component: () => import('../shell/ProjectControlShell.vue'),
      redirect: `${basePath}/overview`,
      meta: {
        ...baseMeta,
        singleTabKey: CONTROL_V2_SINGLE_TAB_KEY,
      },
      children: [...coreChildren, ...extendedChildren],
    },
  ];
}
