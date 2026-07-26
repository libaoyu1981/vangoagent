import AxeBuilder from '@axe-core/playwright';
import { expect, type Page, test } from 'playwright/test';

const ACCESS_STATE = {
  accessCodes: ['*'],
  accessToken: 'e2e-superagent-control-v2-token',
  isAccessChecked: false,
  refreshToken: 'e2e-superagent-control-v2-refresh-token',
  tenantId: '1',
  visitTenantId: '1',
};

const GENERIC_READONLY_ROUTES = [
  ['doctor', '/superagent/control/cockpit/doctor'],
  ['ops', '/superagent/control/cockpit/ops'],
  ['approvals', '/superagent/control/governance/approvals'],
  ['budget', '/superagent/control/governance/budget'],
  ['secrets', '/superagent/control/governance/secrets'],
  ['config', '/superagent/control/governance/config'],
  ['automation', '/superagent/control/governance/automation'],
  ['im', '/superagent/control/governance/im'],
  ['profiles', '/superagent/control/assets/profiles'],
  ['tools', '/superagent/control/assets/tools'],
  ['mcp', '/superagent/control/assets/mcp'],
  ['skills', '/superagent/control/assets/skills'],
  ['models', '/superagent/control/assets/models'],
  ['rag', '/superagent/control/knowledge/rag'],
] as const;

function json(data: unknown) {
  return {
    body: JSON.stringify(data),
    contentType: 'application/json',
  };
}

async function installControlV2Fixture(page: Page) {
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
          user: {
            id: 1,
            nickname: 'Control v2 reviewer',
            username: 'control-v2-reviewer',
          },
        },
      }),
    );
  });
  await page.route('**/system/auth/refresh-token**', async (route) => {
    await route.fulfill(
      json({
        code: 0,
        data: {
          accessToken: ACCESS_STATE.accessToken,
          refreshToken: ACCESS_STATE.refreshToken,
        },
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
    await route.fulfill(
      json({
        dependencies: {
          persistence: { backend: 'sqlite', ok: true },
        },
        ok: true,
      }),
    );
  });
  await page.route('**/v1/**', async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith('/v1/agent/profiles')) {
      await route.fulfill(
        json({
          data: [
            {
              key: 'biao',
              name: 'biao',
              project_code: 'biao',
              default_model: 'glm-5.2',
              default_skill: 'biao-assistant',
              available: true,
            },
          ],
          scope: { project: 'biao', tenant_id: '1' },
        }),
      );
      return;
    }
    if (url.pathname.endsWith('/v1/admin/runs')) {
      await route.fulfill(
        json({
          data: [
            {
              agent_profile: 'biao',
              event_count: 3,
              last_event_type: 'final',
              run_id: 'run-e2e-1',
              status: 'succeeded',
              updated_at: '2026-07-12T00:00:00Z',
            },
          ],
          summary: { payload_included: false, project: 'biao', run_count: 1 },
        }),
      );
      return;
    }
    if (url.pathname.endsWith('/v1/admin/approvals')) {
      if (route.request().method() !== 'GET') {
        await route.fulfill(json({ ok: true, data: { status: 'committed' } }));
        return;
      }
      await route.fulfill(
        json({
          data: [
            {
              approval_id: 'approval-e2e-1',
              expected_version: 'v1',
              operation: 'tool.execute',
              project: 'biao',
              resource_id: 'tool-1',
              resource_type: 'tool',
              status: 'pending',
              tool_name: 'demo.tool',
              user_id: 'alice',
            },
          ],
          scope: { project: 'biao', tenant_id: '1' },
          summary: { pending: 1 },
        }),
      );
      return;
    }
    if (url.pathname.endsWith('/v1/approvals/approval-e2e-1/resolve')) {
      await route.fulfill(json({ ok: true, data: { approval_id: 'approval-e2e-1', status: 'committed' } }));
      return;
    }
    if (url.pathname.endsWith('/v1/admin/config/migration/status')) {
      await route.fulfill(
        json({
          data: {
            domains: {
              'memory.policy': {
                active_version: 1,
                approved_count: 1,
                domain: 'memory.policy',
                latest_version: 2,
                proposed_count: 1,
                version_count: 2,
              },
            },
            summary: { domain_count: 1, proposed_count: 1 },
          },
          scope: { project: 'biao', tenant_id: '1' },
        }),
      );
      return;
    }
    if (url.pathname.startsWith('/v1/admin/config/migration/') && route.request().method() === 'POST') {
      await route.fulfill(json({ ok: true, data: { status: 'ok' } }));
      return;
    }
    if (url.pathname.endsWith('/v1/admin/automation/status')) {
      await route.fulfill(
        json({
          data: {
            global_kill_switch: false,
            jobs: [],
            recent_runs: [],
            scheduler_enabled: true,
            webhooks: [],
          },
          scope: { project: 'biao', tenant_id: '1' },
          summary: { jobs: 1, webhooks: 1 },
        }),
      );
      return;
    }
    if (url.pathname.endsWith('/v1/admin/automation/jobs')) {
      await route.fulfill(
        json({
          data: [
            {
              enabled: false,
              job_id: 'job-e2e-1',
              name: 'job-e2e',
              project: 'biao',
              status: 'proposed',
              version: 1,
            },
          ],
          scope: { project: 'biao', tenant_id: '1' },
          summary: { jobs: 1 },
        }),
      );
      return;
    }
    if (url.pathname.endsWith('/v1/admin/automation/webhooks')) {
      await route.fulfill(
        json({
          data: [
            {
              enabled: false,
              mapping_id: 'webhook-e2e-1',
              name: 'webhook-e2e',
              project: 'biao',
              status: 'approved',
              version: 1,
            },
          ],
          scope: { project: 'biao', tenant_id: '1' },
          summary: { webhooks: 1 },
        }),
      );
      return;
    }
    if (url.pathname.includes('/v1/admin/automation/') && route.request().method() === 'POST') {
      await route.fulfill(json({ ok: true, data: { status: 'ok' }, operation: { status: 'succeeded' } }));
      return;
    }
    if (url.pathname.endsWith('/v1/memories')) {
      await route.fulfill(
        json({
          data: [
            {
              classification: 'internal',
              content_included: false,
              content_length: 12,
              id: 1,
              name: 'memory-e2e',
              status: 'approved',
              type: 'fact',
              user_id: 'alice',
            },
          ],
          policy: { reveal_export: { supported: false } },
          scope: { project: 'biao', tenant_id: '1' },
          summary: { content_included: false, total: 1 },
        }),
      );
      return;
    }
    if (url.pathname.endsWith('/v1/admin/memories/review')) {
      await route.fulfill(
        json({
          data: [
            {
              classification: 'internal',
              content_included: false,
              content_length: 12,
              id: 2,
              name: 'memory-review-e2e',
              status: 'pending',
              type: 'fact',
              user_id: 'alice',
            },
          ],
          policy: { reveal_export: { supported: false } },
          scope: { project: 'biao', tenant_id: '1' },
          summary: { content_included: false, pending_review: 1, total: 1 },
        }),
      );
      return;
    }
    if (/\/v1\/admin\/memories\/\d+\/(approve|reject)$/.test(url.pathname) && route.request().method() === 'POST') {
      await route.fulfill(json({ ok: true }));
      return;
    }
    if (/\/v1\/admin\/memories\/\d+$/.test(url.pathname) && route.request().method() === 'DELETE') {
      await route.fulfill(json({ ok: true }));
      return;
    }
    await route.fulfill(json({ data: [], scope: { project: 'biao', tenant_id: '1' } }));
  });
}

function collectConsoleFailures(page: Page) {
  const failures: string[] = [];
  const benign = ['ResizeObserver loop completed', 'ResizeObserver loop limit exceeded'];
  page.on('console', (message) => {
    if (!['error', 'warning'].includes(message.type())) return;
    const text = message.text();
    if (benign.some((item) => text.includes(item))) return;
    failures.push(`${message.type()}: ${text}`);
  });
  page.on('pageerror', (error) => {
    failures.push(`pageerror: ${error.message}`);
  });
  return failures;
}

async function installScrollSpacer(page: Page) {
  await page.addStyleTag({
    content: '.control-v2-shell { min-height: 1800px !important; }',
  });
}

test.beforeEach(async ({ page }) => {
  await installControlV2Fixture(page);
});

test('control v2 cold deep links lazy-load first readonly route chunks without legacy mega-view', async ({ page }) => {
  const consoleFailures = collectConsoleFailures(page);
  const controlModuleRequests: string[] = [];
  page.on('requestfinished', (request) => {
    const url = request.url();
    if (url.includes('/src/views/superagent/control')) {
      controlModuleRequests.push(url);
    }
  });

  await page.goto('/superagent/control/knowledge/memory?project=biao');

  await expect(page.locator('.control-v2-shell')).toBeVisible();
  await expect(page.locator('[data-section="knowledge"]')).toBeVisible();
  await expect(page.locator('.control-v2-view-card').first()).toBeVisible();
  await expect
    .poll(async () => controlModuleRequests.some((url) => url.includes('control-v2/views/project/memory/MemoryView.vue')))
    .toBe(true);
  expect(controlModuleRequests.some((url) => url.includes('/control/index.vue'))).toBe(false);

  const singleTabKey = await page.evaluate(() => {
    const app = (document.querySelector('#app') as any)?.__vue_app__;
    return app?.config?.globalProperties?.$router?.currentRoute?.value?.meta?.singleTabKey;
  });
  expect(singleTabKey).toBe('superagent-control-v2');

  const axe = await new AxeBuilder({ page }).include('.control-v2-shell').analyze();
  expect(axe.violations).toEqual([]);
  expect(consoleFailures).toEqual([]);
});

test('control v2 keeps one route shell and restores scroll on browser history navigation', async ({ page }) => {
  const consoleFailures = collectConsoleFailures(page);
  await page.goto('/superagent/control/knowledge/memory?project=biao');
  await installScrollSpacer(page);
  await expect(page.locator('.control-v2-shell')).toBeVisible();

  await page.evaluate(() => window.scrollTo(0, 420));
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(0);

  await page.locator('a[href*="/superagent/control/cockpit/runs"]').first().click();
  await expect(page).toHaveURL(/\/superagent\/control\/cockpit\/runs\?project=biao/);
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);

  await page.evaluate(() => window.scrollTo(0, 260));
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(0);

  await page.goBack();
  await expect(page).toHaveURL(/\/superagent\/control\/knowledge\/memory\?project=biao/);
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThanOrEqual(250);

  const singleTabKey = await page.evaluate(() => {
    const app = (document.querySelector('#app') as any)?.__vue_app__;
    return app?.config?.globalProperties?.$router?.currentRoute?.value?.meta?.singleTabKey;
  });
  expect(singleTabKey).toBe('superagent-control-v2');
  expect(consoleFailures).toEqual([]);
});

test('control v2 renders real readonly overview runs and memory data surfaces', async ({ page }) => {
  const consoleFailures = collectConsoleFailures(page);

  await page.goto('/superagent/control/overview?project=biao');
  await expect(page.locator('[data-testid="control-v2-overview-real-data"]')).toBeVisible();
  await expect(page.locator('.ant-statistic')).toHaveCount(4);
  await expect(page.locator('.ant-table')).toHaveCount(2);
  await expect(page.locator('td[title="run-e2e-1"]')).toHaveCount(1);

  await page.goto('/superagent/control/cockpit/runs?project=biao');
  await expect(page.locator('[data-testid="control-v2-runs-real-data"]')).toBeVisible();
  await expect(page.locator('td[title="run-e2e-1"]')).toHaveCount(1);
  await expect(page.locator('.ant-table')).toHaveCount(1);

  await page.goto('/superagent/control/knowledge/memory?project=biao');
  await expect(page.locator('[data-testid="control-v2-memory-real-data"]')).toBeVisible();
  await expect(page.locator('td[title="memory-e2e"]')).toHaveCount(1);
  await expect(page.locator('.ant-table')).toHaveCount(2);

  expect(consoleFailures).toEqual([]);
});

test('control v2 connects every formerly unsupported project route to readonly data surfaces', async ({ page }) => {
  test.setTimeout(120_000);
  const consoleFailures = collectConsoleFailures(page);

  await page.goto('/superagent/control/overview?project=biao');
  await expect(page.locator('.control-v2-shell')).toBeVisible();
  await expect(page.locator('.control-v2-shell__nav-link').filter({ hasText: 'unsupported' })).toHaveCount(0);
  await expect(page.locator('.control-v2-shell__nav-link').filter({ hasText: 'read-only' })).toHaveCount(0);

  for (const [view, path] of GENERIC_READONLY_ROUTES) {
    await page.goto(`${path}?project=biao`);
    await expect(page.locator('.control-v2-shell')).toBeVisible();
    await expect(page.locator(`[data-testid="control-v2-generic-real-data"][data-view="${view}"]`)).toBeVisible();
    await (['approvals', 'automation', 'config'].includes(view) ? expect(page.locator('text=本页已接入本地写操作')).toBeVisible() : expect(page.locator('text=当前仅开放只读数据，写操作未开放')).toHaveCount(0));
    await expect(page.locator('.ant-table').first()).toBeVisible();
  }

  expect(consoleFailures).toEqual([]);
});

test('control v2 exposes prioritized write actions for approvals memory config and automation', async ({ page }) => {
  test.setTimeout(90_000);
  const consoleFailures = collectConsoleFailures(page);
  const submitted: string[] = [];
  page.on('dialog', async (dialog) => {
    await dialog.accept();
  });
  const submitReasonModal = async () => {
    const input = page.locator('[data-testid="control-v2-reason-input"]');
    await input.fill('local e2e reason');
    await page.locator('.ant-modal-confirm-btns .ant-btn-primary').click();
    await expect(input).toHaveCount(0);
  };
  page.on('request', (request) => {
    if (request.method() === 'GET') return;
    const url = new URL(request.url());
    if (url.pathname.includes('/v1/')) submitted.push(`${request.method()} ${url.pathname}`);
  });

  await page.goto('/superagent/control/governance/approvals?project=biao');
  await expect(page.locator('[data-testid="control-v2-generic-real-data"][data-view="approvals"]')).toBeVisible();
  await page.locator('[data-testid="control-v2-action-approval:approval-e2e-1:approve"]').click();
  await submitReasonModal();
  await expect.poll(() => submitted.some((item) => item.includes('/v1/approvals/approval-e2e-1/resolve'))).toBe(true);

  await page.goto('/superagent/control/knowledge/memory?project=biao');
  await expect(page.locator('[data-testid="control-v2-memory-real-data"]')).toBeVisible();
  await page.locator('[data-testid="control-v2-action-memory:2:approve"]').click();
  await submitReasonModal();
  await expect.poll(() => submitted.some((item) => item.includes('/v1/admin/memories/2/approve'))).toBe(true);

  await page.goto('/superagent/control/governance/config?project=biao');
  await expect(page.locator('[data-testid="control-v2-generic-real-data"][data-view="config"]')).toBeVisible();
  await page.locator('[data-testid="control-v2-action-config:memory.policy:propose"]').click();
  await submitReasonModal();
  await expect.poll(() => submitted.some((item) => item.includes('/v1/admin/config/migration/propose'))).toBe(true);

  await page.goto('/superagent/control/governance/automation?project=biao');
  await expect(page.locator('[data-testid="control-v2-generic-real-data"][data-view="automation"]')).toBeVisible();
  await page.locator('[data-testid="control-v2-action-job:job-e2e-1:approve"]').click();
  await submitReasonModal();
  await expect.poll(() => submitted.some((item) => item.includes('/v1/admin/automation/jobs/job-e2e-1/approve'))).toBe(true);

  expect(consoleFailures).toEqual([]);
});
