import { expect, type Page } from 'playwright/test';

type AccessState = {
  accessCodes: string[];
  accessToken: string;
  isAccessChecked: boolean;
  refreshToken: string;
  tenantId?: string;
  visitTenantId?: string;
};

export async function applyAuthBaseline(page: Page) {
  await page.addInitScript(() => {
    const benignResizeObserverMessages = new Set([
      'ResizeObserver loop completed with undelivered notifications.',
      'ResizeObserver loop limit exceeded',
    ]);
    window.addEventListener(
      'error',
      (event) => {
        const message = String(event.message || event.error?.message || '');
        if (!benignResizeObserverMessages.has(message)) {
          return;
        }
        event.preventDefault();
        event.stopImmediatePropagation();
      },
      true,
    );
  });

  const accessToken = process.env.VANGO_E2E_ACCESS_TOKEN;
  if (!accessToken) {
    return;
  }
  const refreshToken = process.env.VANGO_E2E_REFRESH_TOKEN || accessToken;
  const tenantId = process.env.VANGO_E2E_TENANT_ID || '1';
  const state: AccessState = {
    accessCodes: ['*'],
    accessToken,
    isAccessChecked: true,
    refreshToken,
    tenantId,
    visitTenantId: tenantId,
  };
  const namespaces = [
    process.env.VANGO_E2E_STORE_NAMESPACE,
    'vango-agent-web-5.7.0-dev',
    'vango-agent-web-undefined-dev',
    'vben-admin-5.7.0-dev',
  ].filter(Boolean) as string[];

  await page.addInitScript(
    ({ namespaces, state }) => {
      for (const namespace of namespaces) {
        window.localStorage.setItem(`${namespace}-core-access`, JSON.stringify(state));
      }
    },
    { namespaces, state },
  );
}

export async function expectNoClientCrash(page: Page) {
  await page.waitForLoadState('domcontentloaded');
  // A cold Vite build may mount the shell after DOMContentLoaded.  Do not
  // mistake that route-ready interval for a blank-page failure.
  await expect
    .poll(async () => (await page.locator('body').innerText()).trim().length, {
      timeout: 10_000,
    })
    .toBeGreaterThan(0);
  const body = await page.locator('body').innerText();
  const lower = body.toLowerCase();
  const blocked = [
    'cannot read properties',
    'unhandled error',
    'internal server error',
    'vite error',
    'failed to fetch dynamically imported module',
  ];
  for (const marker of blocked) {
    if (lower.includes(marker)) {
      throw new Error(`client crash marker found: ${marker}`);
    }
  }
}
