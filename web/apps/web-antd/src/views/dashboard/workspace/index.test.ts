// @vitest-environment happy-dom

import type { App } from 'vue';

import { createApp, nextTick } from 'vue';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type {
  WorkspaceAgentDto,
  WorkspaceListResponse,
} from '#/api/superagent/workspaces';

import { WorkspaceApiError } from '#/api/superagent/workspaces';

import WorkspacePage from './index.vue';

const pageMocks = vi.hoisted(() => ({
  listWorkspaces: vi.fn(),
  push: vi.fn(),
  resolve: vi.fn((path: string) => ({ href: `#${path}` })),
  setAgentEnabled: vi.fn(),
}));

vi.mock('#/api/superagent/workspaces', async (importOriginal) => {
  const actual =
    await importOriginal<typeof import('#/api/superagent/workspaces')>();
  return {
    ...actual,
    workspaceApi: {
      ...actual.workspaceApi,
      listWorkspaces: pageMocks.listWorkspaces,
      setAgentEnabled: pageMocks.setAgentEnabled,
    },
  };
});

vi.mock('@vben/icons', () => ({
  IconifyIcon: { template: '<span aria-hidden="true"></span>' },
}));

vi.mock('@vben/stores', () => ({
  useUserStore: () => ({ userInfo: { nickname: '测试管理员' } }),
}));

vi.mock('vue-router', () => ({
  useRouter: () => ({
    push: pageMocks.push,
    resolve: pageMocks.resolve,
  }),
}));

const NOW = '2026-07-27T00:00:00Z';
const mountedApps: Array<{ app: App; container: HTMLDivElement }> = [];

function agent(
  profileKey: 'crm' | 'erp' | 'mall',
  overrides: Partial<WorkspaceAgentDto> = {},
): WorkspaceAgentDto {
  return {
    agent_instance_id: `agi_${profileKey}`,
    created_at: NOW,
    disabled_reason: null,
    enabled: true,
    profile_key: profileKey,
    project_id: profileKey,
    status: 'enabled',
    updated_at: NOW,
    version: 1,
    workspace_id: 'wsp_default',
    ...overrides,
  };
}

function payload(
  agents: WorkspaceAgentDto[] = [agent('crm'), agent('erp'), agent('mall')],
): WorkspaceListResponse {
  return {
    data: [
      {
        agents,
        created_at: NOW,
        is_default: true,
        name: 'Community Workspace',
        slug: 'community-default',
        status: 'active',
        updated_at: NOW,
        version: 1,
        workspace_id: 'wsp_default',
      },
    ],
    meta: {
      allowed_profile_keys: ['crm', 'erp', 'mall'],
      edition: 'community',
      enabled_agents: {
        current: agents.filter((item) => item.enabled).length,
        limit: 3,
      },
      workspace: { current: 1, limit: 1 },
    },
  };
}

function deferred<T>() {
  let reject!: (reason?: unknown) => void;
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((accept, decline) => {
    resolve = accept;
    reject = decline;
  });
  return { promise, reject, resolve };
}

function mountPage() {
  const container = document.createElement('div');
  document.body.append(container);
  const app = createApp(WorkspacePage);
  app.mount(container);
  mountedApps.push({ app, container });
  return container;
}

async function flushAsync() {
  await nextTick();
  await Promise.resolve();
  await nextTick();
  await Promise.resolve();
  await nextTick();
}

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  for (const { app, container } of mountedApps.splice(0)) {
    app.unmount();
    container.remove();
  }
  vi.unstubAllGlobals();
});

describe('community workspace page', () => {
  it('shows loading then renders only API-backed CRM, ERP and Mall cards', async () => {
    const request = deferred<WorkspaceListResponse>();
    pageMocks.listWorkspaces.mockReturnValue(request.promise);
    const container = mountPage();

    expect(
      container.querySelector('[data-testid="workspace-loading"]'),
    ).not.toBeNull();
    expect(
      container.querySelectorAll('[data-testid^="agent-card-"]'),
    ).toHaveLength(0);

    request.resolve(payload());
    await flushAsync();

    expect(container.textContent).toContain(
      'CRM、ERP、Mall 都在同一个工作空间中',
    );
    expect(
      container.querySelector('[data-testid="workspace-quota"]')?.textContent,
    ).toContain('Workspace 1/1');
    expect(
      container.querySelector('[data-testid="agent-quota"]')?.textContent,
    ).toContain('Agent 3/3');
    const cards = Array.from(
      container.querySelectorAll('[data-testid^="agent-card-"]'),
    );
    expect(cards).toHaveLength(3);
    expect(cards.map((card) => card.getAttribute('data-testid'))).toEqual([
      'agent-card-crm',
      'agent-card-erp',
      'agent-card-mall',
    ]);
    expect(container.textContent).not.toContain('凡果智标');
    expect(container.textContent).not.toContain('延长物流');
  });

  it('shows a safe error with retry and never falls back to PROJECTS', async () => {
    pageMocks.listWorkspaces.mockRejectedValueOnce(
      new WorkspaceApiError('工作空间服务暂时不可用。', {
        code: 'WORKSPACE_STORAGE_UNAVAILABLE',
        retryable: true,
        status: 503,
      }),
    );
    const container = mountPage();
    await flushAsync();

    expect(
      container.querySelector('[data-testid="workspace-error"]')?.textContent,
    ).toContain('工作空间服务暂时不可用');
    expect(
      container.querySelectorAll('[data-testid^="agent-card-"]'),
    ).toHaveLength(0);

    pageMocks.listWorkspaces.mockResolvedValueOnce(payload());
    const retry = Array.from(container.querySelectorAll('button')).find(
      (button) => button.textContent?.includes('重新加载'),
    );
    retry?.click();
    await flushAsync();

    expect(pageMocks.listWorkspaces).toHaveBeenCalledTimes(2);
    expect(
      container.querySelectorAll('[data-testid^="agent-card-"]'),
    ).toHaveLength(3);
  });

  it('fails closed on an empty or damaged workspace aggregate', async () => {
    pageMocks.listWorkspaces.mockResolvedValue({
      data: [],
      meta: {
        allowed_profile_keys: ['crm', 'erp', 'mall'],
        edition: 'community',
        enabled_agents: { current: 0, limit: 3 },
        workspace: { current: 0, limit: 1 },
      },
    });
    const container = mountPage();
    await flushAsync();

    expect(
      container.querySelector('[data-testid="workspace-damaged"]')?.textContent,
    ).toContain('不会回退到静态项目列表');
    expect(
      container.querySelectorAll('[data-testid^="agent-card-"]'),
    ).toHaveLength(0);
  });

  it('disables with the current version, blocks double-clicks and prevents entry', async () => {
    pageMocks.listWorkspaces.mockResolvedValue(payload());
    const mutation = deferred<WorkspaceAgentDto>();
    pageMocks.setAgentEnabled.mockReturnValue(mutation.promise);
    const open = vi.fn(() => ({ closed: false }));
    vi.stubGlobal('open', open);
    const container = mountPage();
    await flushAsync();

    const toggle = container.querySelector<HTMLButtonElement>(
      '[data-testid="agent-toggle-crm"]',
    );
    toggle?.click();
    toggle?.click();
    await nextTick();

    expect(pageMocks.setAgentEnabled).toHaveBeenCalledTimes(1);
    expect(pageMocks.setAgentEnabled).toHaveBeenCalledWith({
      enabled: false,
      expectedVersion: 1,
      profileKey: 'crm',
      workspaceId: 'wsp_default',
    });
    expect(toggle?.disabled).toBe(true);

    mutation.resolve(
      agent('crm', {
        disabled_reason: '管理员已停用',
        enabled: false,
        status: 'disabled',
        version: 2,
      }),
    );
    await flushAsync();

    expect(
      container.querySelector('[data-testid="agent-quota"]')?.textContent,
    ).toContain('Agent 2/3');
    const enter = container.querySelector<HTMLButtonElement>(
      '[data-testid="agent-enter-crm"]',
    );
    expect(enter?.disabled).toBe(true);
    enter?.click();
    expect(open).not.toHaveBeenCalled();
    expect(container.textContent).toContain('管理员已停用');
  });

  it('refreshes after 412 without replaying the user mutation', async () => {
    const refreshed = payload([
      agent('crm', { version: 2 }),
      agent('erp'),
      agent('mall'),
    ]);
    pageMocks.listWorkspaces
      .mockResolvedValueOnce(payload())
      .mockResolvedValueOnce(refreshed);
    pageMocks.setAgentEnabled.mockRejectedValueOnce(
      new WorkspaceApiError('Agent 状态已变化。', {
        code: 'AGENT_VERSION_CONFLICT',
        status: 412,
      }),
    );
    const container = mountPage();
    await flushAsync();

    container
      .querySelector<HTMLButtonElement>('[data-testid="agent-toggle-crm"]')
      ?.click();
    await flushAsync();

    expect(pageMocks.setAgentEnabled).toHaveBeenCalledTimes(1);
    expect(pageMocks.listWorkspaces).toHaveBeenCalledTimes(2);
    expect(
      container.querySelector('[data-testid="workspace-notice"]')?.textContent,
    ).toContain('页面已刷新');
    expect(
      container.querySelector('[data-testid="agent-card-crm"]')?.textContent,
    ).toContain('v2');
  });

  it('opens only an enabled Agent using its API project id', async () => {
    pageMocks.listWorkspaces.mockResolvedValue(payload());
    const open = vi.fn(() => ({ closed: false }));
    vi.stubGlobal('open', open);
    const container = mountPage();
    await flushAsync();

    container
      .querySelector<HTMLButtonElement>('[data-testid="agent-enter-erp"]')
      ?.click();

    expect(pageMocks.resolve).toHaveBeenCalledWith('/agent/erp');
    expect(open).toHaveBeenCalledWith(
      '#/agent/erp',
      '_blank',
      'noopener,noreferrer',
    );
    expect(pageMocks.push).not.toHaveBeenCalled();
  });
});
