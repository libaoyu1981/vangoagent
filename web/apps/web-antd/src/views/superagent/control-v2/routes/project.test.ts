import { describe, expect, it } from 'vitest';

import { CONTROL_ROUTE_RECORDS } from '../../control/controlRoutes';
import { CONTROL_V2_EXTENDED_ROUTE_RECORDS } from './extendedRegistry';
import { buildControlV2Routes, CONTROL_V2_SINGLE_TAB_KEY } from './project';

describe('buildControlV2Routes', () => {
  const routes = buildControlV2Routes('/superagent/control', {
    requiresAuth: true,
    title: 'VangoAgent 控制台',
  });
  const parent = routes[0];
  if (!parent) {
    throw new Error('buildControlV2Routes 必须返回父级 shell 路由');
  }
  const children = parent.children ?? [];

  it('mounts the ProjectControlShell with an overview redirect and the control-v2 tab key', () => {
    expect(parent.name).toBe('SuperAgentControl');
    expect(parent.redirect).toBe('/superagent/control/overview');
    expect(parent.meta?.singleTabKey).toBe(CONTROL_V2_SINGLE_TAB_KEY);
  });

  it('appends the 8 extended children after the core 17 views (additive, same tab)', () => {
    expect(children.length).toBe(
      CONTROL_ROUTE_RECORDS.length + CONTROL_V2_EXTENDED_ROUTE_RECORDS.length,
    );

    const extendedNames = new Set(CONTROL_V2_EXTENDED_ROUTE_RECORDS.map((record) => record.name));
    const extendedChildren = children.filter((child) => extendedNames.has(String(child.name)));
    expect(extendedChildren).toHaveLength(CONTROL_V2_EXTENDED_ROUTE_RECORDS.length);

    for (const child of extendedChildren) {
      expect(child.meta?.controlV2Extended).toBe(true);
      expect(child.meta?.singleTabKey).toBe(CONTROL_V2_SINGLE_TAB_KEY);
      expect(typeof child.component).toBe('function');
    }
  });

  it('keeps all child route names and paths unique', () => {
    const names = children.map((child) => child.name);
    const paths = children.map((child) => child.path);
    expect(new Set(names).size).toBe(names.length);
    expect(new Set(paths).size).toBe(paths.length);
  });
});
