import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

import {
  P16_WORKSPACE_PORTFOLIO_REGISTERED,
  P16_WORKSPACE_PORTFOLIO_ROUTE,
} from './workspacePortfolio';

const here = dirname(fileURLToPath(import.meta.url));

describe('P16 workspace portfolio build-proof (D4 landmine disposition)', () => {
  it('is an explicit build-proof that is not registered this batch', () => {
    expect(P16_WORKSPACE_PORTFOLIO_REGISTERED).toBe(false);
    expect(P16_WORKSPACE_PORTFOLIO_ROUTE.path).toBe('/workspace');
  });

  it('points the route component at the real PortfolioView, not the constants module', () => {
    const source = readFileSync(resolve(here, 'workspacePortfolio.ts'), 'utf8');
    expect(source).toContain('workspace-v2/PortfolioView.vue');
    // The old landmine (component pointing at the non-component constants module) is gone.
    expect(source).not.toContain("import('../../workspace-v2')");
  });

  it('is not registered by the core router (no /workspace route, no import)', () => {
    const core = readFileSync(
      resolve(here, '../../../../router/routes/core.ts'),
      'utf8',
    );
    expect(core).not.toContain('workspacePortfolio');
    expect(core).not.toContain('P16_WORKSPACE_PORTFOLIO_ROUTE');
    expect(core).not.toMatch(/["']\/workspace["']/);
  });
});
