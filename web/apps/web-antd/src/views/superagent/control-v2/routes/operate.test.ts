import { describe, expect, it } from 'vitest';

import {
  buildControlV2OperateRoutes,
  CONTROL_V2_OPERATE_NAV_SECTIONS,
  CONTROL_V2_OPERATE_SINGLE_TAB_KEY,
  CONTROL_V2_OPERATE_VIEWS,
} from './operate';
import { CONTROL_V2_SINGLE_TAB_KEY } from './project';

const EXPECTED_VIEWS = [
  'overview',
  'fleet',
  'cost',
  'admin',
  'compliance',
  'resilience',
  'rollout',
];

describe('control-v2 operate registry (P27–P30 platform views)', () => {
  it('registers the 7 platform operate views', () => {
    expect(new Set(CONTROL_V2_OPERATE_VIEWS)).toEqual(new Set(EXPECTED_VIEWS));
  });

  it('operate tab key is distinct from the project control tab key', () => {
    expect(CONTROL_V2_OPERATE_SINGLE_TAB_KEY).toBe('superagent-operate-v2');
    expect(CONTROL_V2_OPERATE_SINGLE_TAB_KEY).not.toBe(CONTROL_V2_SINGLE_TAB_KEY);
  });

  it('builds one shell route with one child per view, unique names and paths', () => {
    const routes = buildControlV2OperateRoutes('/superagent/operate', {
      requiresAuth: true,
      title: 'VangoAgent 平台 Operate',
    });
    expect(routes).toHaveLength(1);

    const parent = routes[0];
    if (!parent) {
      throw new Error('buildControlV2OperateRoutes 必须返回父级 shell 路由');
    }
    expect(parent.name).toBe('SuperAgentOperate');
    expect(parent.redirect).toBe('/superagent/operate/overview');
    expect(parent.meta?.singleTabKey).toBe(CONTROL_V2_OPERATE_SINGLE_TAB_KEY);

    const children = parent.children ?? [];
    expect(children).toHaveLength(7);

    const names = children.map((child) => child.name);
    const paths = children.map((child) => child.path);
    expect(new Set(names).size).toBe(7);
    expect(new Set(paths).size).toBe(7);

    for (const child of children) {
      expect(child.meta?.singleTabKey).toBe(CONTROL_V2_OPERATE_SINGLE_TAB_KEY);
      expect(child.meta?.controlV2Operate).toBe(true);
      expect(child.meta?.pendingBatch).toMatch(/^P(27|28|29|30)$/);
      expect(typeof child.component).toBe('function');
    }
  });

  it('nav sections cover every operate view exactly once with registry route names', () => {
    const navViews = CONTROL_V2_OPERATE_NAV_SECTIONS.flatMap((section) =>
      section.views.map((view) => view.key),
    );
    expect(new Set(navViews)).toEqual(new Set(CONTROL_V2_OPERATE_VIEWS));
    expect(navViews).toHaveLength(7);

    for (const section of CONTROL_V2_OPERATE_NAV_SECTIONS) {
      for (const view of section.views) {
        expect(view.name).toBe(`SuperAgentOperate${view.key.charAt(0).toUpperCase()}${view.key.slice(1)}`);
      }
    }
  });
});
