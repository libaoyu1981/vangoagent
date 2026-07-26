/**
 * P16 WorkspacePortfolioV2 route proof.
 *
 * Keeps current hash history. New links use canonical route shape and legacy
 * redirect replaces old /superagent/control/*?project= bookmarks only after
 * registry ID mapping is trusted. The route is behind control_v2_enabled and
 * remains a build proof, not P17 production pilot enablement.
 */

/**
 * 静态断言:P16 Portfolio 路由是 build-proof,**本批不注册**。
 *
 * core.ts 不 import 本模块、不注册 `/workspace`;`component` 指向真实 Vue 组件
 * `workspace-v2/PortfolioView.vue`(而非常量模块 `workspace-v2/index.ts`),以拆除
 * "路由 component 指向非组件模块" 的哑弹——即便未来误注册也会渲染真值态而非崩溃。
 * 若要真正注册,必须先接入真实 Portfolio 读端点并过契约测试(P17+),届时翻转此常量。
 */
export const P16_WORKSPACE_PORTFOLIO_REGISTERED = false as const;

export const P16_WORKSPACE_PORTFOLIO_ROUTE = {
  name: 'WorkspacePortfolioV2',
  path: '/workspace',
  component: () => import('../../workspace-v2/PortfolioView.vue'),
  meta: {
    title: 'VangoAgent Workspace Portfolio',
    featureFlag: 'control_v2_enabled',
    shell: ['ProjectControlShell', 'AgentLifecycleShell', 'Context Bar'],
    authority: 'P13 Registry / P15 Stage 1a approved read contract',
    canonicalRoute: '#/workspace/projects/:projectId/control/:view',
    hashHistory: true,
    singleTab: true,
    chatChunkDependency: false,
  },
} as const;

export const P16_LEGACY_CONTROL_REDIRECT = {
  source: '/superagent/control/*?project=',
  behavior: 'legacy redirect',
  replace: true,
  hashHistory: true,
  canonicalRoute: '#/workspace/projects/:projectId/control/:view',
  unsupportedUnknownProject: true,
} as const;

export function p16WorkspaceCanonicalRoute(projectId: string, view = 'overview') {
  return `#/workspace/projects/${projectId}/control/${view}`;
}
