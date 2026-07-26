import AxeBuilder from '@axe-core/playwright';
import { expect, type Page, test } from 'playwright/test';

/**
 * P2x-R0 只读路由接线 spec（sprint-67）。
 *
 * 运行矩阵(build-time flag,分环境跑):
 *  - 双开:   VITE_CONTROL_V2_ENABLED=1 VITE_CONTROL_V2_OPERATE_ENABLED=1 → 全部新路由可达。
 *  - 仅控制台:VITE_CONTROL_V2_ENABLED=1 (operate 关) + VANGO_E2E_OPERATE=0 → 项目扩展路由可达,平台 Operate 不可达。
 *  - 全关:   由 superagent-p0a.spec.ts 覆盖(legacy /superagent/control,无 /superagent/operate)。
 *
 * 每个新路由:冷直达、console error/warn=0、axe(含暗色模拟)零违规、单页签合并、真值态(unsupported/no_telemetry)。
 */
const OPERATE_ENABLED = process.env.VANGO_E2E_OPERATE !== '0';

const ACCESS_STATE = {
  accessCodes: ['*'],
  accessToken: 'e2e-superagent-p2x-token',
  isAccessChecked: false,
  refreshToken: 'e2e-superagent-p2x-refresh-token',
  tenantId: '1',
  visitTenantId: '1',
};

const EXTENDED_ROUTES = [
  ['alerts', '/superagent/control/observe/alerts', 'control-v2-observe-alerts'],
  ['datasets', '/superagent/control/evaluate/datasets', 'control-v2-evaluate-datasets'],
  ['experiments', '/superagent/control/evaluate/experiments', 'control-v2-evaluate-experiments'],
  ['online-evaluators', '/superagent/control/evaluate/online-evaluators', 'control-v2-evaluate-online-evaluators'],
  ['deployments', '/superagent/control/release/deployments', 'control-v2-release-deployments'],
  ['endpoints', '/superagent/control/release/endpoints', 'control-v2-release-endpoints'],
  ['canary', '/superagent/control/release/canary', 'control-v2-release-canary'],
  ['recovery', '/superagent/control/release/recovery', 'control-v2-release-recovery'],
] as const;

const OPERATE_ROUTES = [
  ['overview', '/superagent/operate/overview', 'control-v2-operate-overview'],
  ['fleet', '/superagent/operate/fleet', 'control-v2-operate-fleet'],
  ['cost', '/superagent/operate/cost', 'control-v2-operate-cost'],
  ['admin', '/superagent/operate/admin', 'control-v2-operate-admin'],
  ['compliance', '/superagent/operate/compliance', 'control-v2-operate-compliance'],
  ['resilience', '/superagent/operate/resilience', 'control-v2-operate-resilience'],
  ['rollout', '/superagent/operate/rollout', 'control-v2-operate-rollout'],
] as const;

const TRUTH_STATE_SELECTOR =
  '.control-v2-async-state[data-state="unsupported"], .control-v2-async-state[data-state="no_telemetry"]';

function json(data: unknown, status = 200) {
  return {
    body: JSON.stringify(data),
    contentType: 'application/json',
    status,
  };
}

async function installFixture(page: Page, options: { v1Status?: number } = {}) {
  await page.addInitScript(
    ({ state }) => {
      const namespaces = [
        'vango-agent-web-5.7.0-dev',
        'vango-agent-web-5.7.0-prod',
        'vango-agent-web-undefined-dev',
        'vben-admin-5.7.0-dev',
      ];
      for (const namespace of namespaces) {
        window.localStorage.setItem(`${namespace}-core-access`, JSON.stringify(state));
      }
    },
    { state: ACCESS_STATE },
  );

  await page.route('**/system/auth/get-permission-info', async (route) => {
    await route.fulfill(
      json({
        code: 0,
        data: {
          menus: [],
          permissions: ['*'],
          roles: ['admin'],
          user: { id: 1, nickname: 'P2x reviewer', username: 'p2x-reviewer' },
        },
      }),
    );
  });
  await page.route('**/system/auth/refresh-token**', async (route) => {
    await route.fulfill(
      json({
        code: 0,
        data: { accessToken: ACCESS_STATE.accessToken, refreshToken: ACCESS_STATE.refreshToken },
      }),
    );
  });
  await page.route('**/system/dict-data/simple-list', async (route) => {
    await route.fulfill(json({ code: 0, data: [] }));
  });
  await page.route('**/system/notify-message/get-unread-count', async (route) => {
    await route.fulfill(json({ code: 0, data: 0 }));
  });
  await page.route('**/health**', async (route) => {
    await route.fulfill(json({ ok: true, model: 'e2e' }));
  });
  await page.route('**/ready**', async (route) => {
    await route.fulfill(json({ ok: true, dependencies: { persistence: { backend: 'sqlite', ok: true } } }));
  });
  await page.route('**/v1/**', async (route) => {
    if (options.v1Status && options.v1Status >= 400) {
      await route.fulfill(json({ detail: `fixture_status_${options.v1Status}` }, options.v1Status));
      return;
    }
    await route.fulfill(json({ data: [], scope: { project: 'biao', tenant_id: '1' } }));
  });
}

function collectConsoleFailures(page: Page) {
  const consoleFailures: string[] = [];
  const benign = ['ResizeObserver loop completed', 'ResizeObserver loop limit exceeded'];
  page.on('console', (message) => {
    if (!['error', 'warning'].includes(message.type())) return;
    const text = message.text();
    if (benign.some((item) => text.includes(item))) return;
    consoleFailures.push(`${message.type()}: ${text}`);
  });
  page.on('pageerror', (error) => {
    consoleFailures.push(`pageerror: ${error.message}`);
  });
  return consoleFailures;
}

async function readSingleTabKey(page: Page) {
  return page.evaluate(() => {
    const app = (document.querySelector('#app') as any)?.__vue_app__;
    return app?.config?.globalProperties?.$router?.currentRoute?.value?.meta?.singleTabKey;
  });
}

async function expectAxeClean(page: Page, include: string) {
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    const results = await new AxeBuilder({ page }).include(include).analyze();
    expect(results.violations, `${scheme}: ${JSON.stringify(results.violations)}`).toEqual([]);
  }
  await page.emulateMedia({ colorScheme: 'light' });
}

test.beforeEach(async ({ page }) => {
  await installFixture(page);
});

test('project extended routes cold-direct render R0 truth states in the merged control tab', async ({ page }) => {
  test.setTimeout(180_000);
  const consoleFailures = collectConsoleFailures(page);

  for (const [, path, testid] of EXTENDED_ROUTES) {
    await page.goto(`${path}?project=biao`);
    await expect(page.locator('.control-v2-shell')).toBeVisible();
    await expect(page.locator(`[data-testid="${testid}"]`)).toBeVisible();
    // 真值态:数据区块显式 unsupported/no_telemetry,绝不空白/0/绿色。
    await expect(page.locator(TRUTH_STATE_SELECTOR).first()).toBeVisible();
    expect(await readSingleTabKey(page)).toBe('superagent-control-v2');
    await expectAxeClean(page, '.control-v2-shell');
  }

  // 扩展导航链接不得出现 unsupported/read-only 文案(与既有 17 视图导航一致)。
  await expect(page.locator('.control-v2-shell__nav-link').filter({ hasText: 'unsupported' })).toHaveCount(0);
  await expect(page.locator('.control-v2-shell__nav-link').filter({ hasText: 'read-only' })).toHaveCount(0);
  expect(consoleFailures).toEqual([]);
});

test('platform operate route matrix: reachable only when its flag is on, in its own tab', async ({ page }) => {
  test.setTimeout(180_000);
  const consoleFailures = collectConsoleFailures(page);

  if (!OPERATE_ENABLED) {
    // 不可达象限:operate flag 关时无任何 /superagent/operate/* 路由,壳在每条路径都不出现。
    for (const [, path] of OPERATE_ROUTES) {
      await page.goto(`${path}?tenant=1`);
      await expect(page.locator('.control-v2-operate-shell')).toHaveCount(0);
    }
    expect(consoleFailures).toEqual([]);
    return;
  }

  for (const [, path, testid] of OPERATE_ROUTES) {
    await page.goto(path);
    await expect(page.locator('.control-v2-operate-shell')).toBeVisible();
    await expect(page.locator('[data-testid="control-v2-operate-shell"]')).toBeVisible();
    await expect(page.locator(`[data-testid="${testid}"]`)).toBeVisible();
    await expect(page.locator(TRUTH_STATE_SELECTOR).first()).toBeVisible();
    // operate 独立页签,不与项目控制台合并。
    expect(await readSingleTabKey(page)).toBe('superagent-operate-v2');
    await expectAxeClean(page, '.control-v2-operate-shell');
  }
  expect(consoleFailures).toEqual([]);
});

test('forbidden (403) and unsupported (501) render as explicit truth states, never blank or green', async ({ page }) => {
  test.setTimeout(90_000);

  await installFixture(page, { v1Status: 403 });
  await page.goto('/superagent/control/cockpit/runs?project=biao');
  await expect(page.locator('.control-v2-async-state[data-state="forbidden"]').first()).toBeVisible();

  await installFixture(page, { v1Status: 501 });
  await page.goto('/superagent/control/cockpit/runs?project=biao&switch=1');
  await expect(page.locator('.control-v2-async-state[data-state="unsupported"]').first()).toBeVisible();
});
