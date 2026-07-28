import { beforeEach, describe, expect, it, vi } from 'vitest';

import type {
  WorkspaceAgentDto,
  WorkspaceListResponse,
  WorkspaceWithAgentsDto,
} from './workspaces';
import {
  createWorkspaceApi,
  WorkspaceApiError,
  workspaceApi,
} from './workspaces';

const authMocks = vi.hoisted(() => ({
  accessStore: {
    accessToken: 'access-token' as null | string,
    isAccessChecked: true,
    refreshToken: 'refresh-token' as null | string,
    setAccessToken: vi.fn(),
    setLoginExpired: vi.fn(),
    setRefreshToken: vi.fn(),
  },
  refreshTokenApi: vi.fn(),
  warning: vi.fn(),
}));

vi.mock('@vben/stores', () => ({
  useAccessStore: () => authMocks.accessStore,
}));

vi.mock('ant-design-vue', () => ({
  message: { warning: authMocks.warning },
}));

vi.mock('#/api/core', () => ({
  refreshTokenApi: authMocks.refreshTokenApi,
}));

const NOW = '2026-07-27T00:00:00Z';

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

function workspace(
  overrides: Partial<WorkspaceWithAgentsDto> = {},
): WorkspaceWithAgentsDto {
  return {
    agents: [agent('crm'), agent('erp'), agent('mall')],
    created_at: NOW,
    is_default: true,
    name: 'Community Workspace',
    slug: 'community-default',
    status: 'active',
    updated_at: NOW,
    version: 1,
    workspace_id: 'wsp_default',
    ...overrides,
  };
}

function listPayload(
  workspaceOverrides: Partial<WorkspaceWithAgentsDto> = {},
): WorkspaceListResponse {
  return {
    data: [workspace(workspaceOverrides)],
    meta: {
      allowed_profile_keys: ['crm', 'erp', 'mall'],
      edition: 'community',
      enabled_agents: { current: 3, limit: 3 },
      workspace: { current: 1, limit: 1 },
    },
  };
}

function jsonResponse(
  payload: unknown,
  options: { etag?: string; status?: number } = {},
) {
  return new Response(JSON.stringify(payload), {
    headers: {
      'Content-Type': 'application/json',
      ...(options.etag ? { ETag: options.etag } : {}),
    },
    status: options.status ?? 200,
  });
}

describe('workspace API client', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    authMocks.accessStore.accessToken = 'access-token';
    authMocks.accessStore.refreshToken = 'refresh-token';
    authMocks.accessStore.isAccessChecked = true;
    authMocks.accessStore.setAccessToken.mockImplementation((token) => {
      authMocks.accessStore.accessToken = token;
    });
    authMocks.accessStore.setRefreshToken.mockImplementation((token) => {
      authMocks.accessStore.refreshToken = token;
    });
  });

  it('loads the strict workspace envelope without cache or tenant headers', async () => {
    const fetcher = vi.fn(
      async (
        _path: string,
        _init?: RequestInit,
        _scope?: { signal?: AbortSignal },
      ) => jsonResponse(listPayload()),
    );
    const api = createWorkspaceApi({ fetcher });

    const result = await api.listWorkspaces();

    expect(result.data[0]?.agents.map((item) => item.profile_key)).toEqual([
      'crm',
      'erp',
      'mall',
    ]);
    const [path, init] = fetcher.mock.calls[0]!;
    expect(path).toBe('/workspaces');
    expect(init).toMatchObject({ cache: 'no-store', method: 'GET' });
    expect(init?.headers).toMatchObject({
      Accept: 'application/json',
      'Cache-Control': 'no-cache',
      Pragma: 'no-cache',
    });
    expect(init?.headers).not.toHaveProperty('tenant-id');
    expect(init?.headers).not.toHaveProperty('X-Vango-Tenant');
  });

  it('sends one UUID idempotency key and the current strong ETag when disabling', async () => {
    const idempotencyKey = vi.fn(() => '550e8400-e29b-41d4-a716-446655440000');
    const fetcher = vi.fn(
      async (
        _path: string,
        _init?: RequestInit,
        _scope?: { signal?: AbortSignal },
      ) =>
        jsonResponse(
          {
            data: agent('crm', {
              disabled_reason: 'Disabled by administrator',
              enabled: false,
              status: 'disabled',
              version: 8,
            }),
          },
          { etag: '"v8"' },
        ),
    );
    const api = createWorkspaceApi({ fetcher, idempotencyKey });

    const result = await api.setAgentEnabled({
      enabled: false,
      expectedVersion: 7,
      profileKey: 'crm',
      workspaceId: 'wsp_default',
    });

    expect(result.enabled).toBe(false);
    expect(idempotencyKey).toHaveBeenCalledTimes(1);
    const [path, init] = fetcher.mock.calls[0]!;
    expect(path).toBe('/workspaces/wsp_default/agents/crm:disable');
    expect(init).toMatchObject({ cache: 'no-store', method: 'POST' });
    expect(init?.headers).toMatchObject({
      'Idempotency-Key': '550e8400-e29b-41d4-a716-446655440000',
      'If-Match': '"v7"',
    });
    expect(init?.headers).not.toHaveProperty('tenant-id');
  });

  it('parses Problem Details and never automatically replays a 412 mutation', async () => {
    const fetcher = vi.fn(
      async (
        _path: string,
        _init?: RequestInit,
        _scope?: { signal?: AbortSignal },
      ) =>
        jsonResponse(
          {
            code: 'AGENT_VERSION_CONFLICT',
            detail: 'Agent 状态已变化。',
            retryable: false,
            status: 412,
            title: 'Agent version conflict',
            type: 'https://docs.vangoagent.example/problems/agent-version-conflict',
          },
          { status: 412 },
        ),
    );
    const api = createWorkspaceApi({
      fetcher,
      idempotencyKey: () => '550e8400-e29b-41d4-a716-446655440001',
    });

    const error = await api
      .setAgentEnabled({
        enabled: false,
        expectedVersion: 1,
        profileKey: 'crm',
        workspaceId: 'wsp_default',
      })
      .catch((caught) => caught);

    expect(error).toBeInstanceOf(WorkspaceApiError);
    expect(error).toMatchObject({
      code: 'AGENT_VERSION_CONFLICT',
      detail: 'Agent 状态已变化。',
      retryable: false,
      status: 412,
    });
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it('rejects a successful bare resource instead of masking contract drift', async () => {
    const fetcher = vi.fn(
      async (
        _path: string,
        _init?: RequestInit,
        _scope?: { signal?: AbortSignal },
      ) => jsonResponse(workspace()),
    );
    const api = createWorkspaceApi({ fetcher });

    await expect(api.listWorkspaces()).rejects.toMatchObject({
      code: 'WORKSPACE_RESPONSE_INVALID',
    });
  });

  it('uses the shared /v1 bearer flow and refreshes a 401 exactly once', async () => {
    authMocks.refreshTokenApi.mockResolvedValue({
      data: {
        accessToken: 'new-access-token',
        refreshToken: 'new-refresh-token',
      },
    });
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response('', { status: 401 }))
      .mockResolvedValueOnce(jsonResponse(listPayload()));
    vi.stubGlobal('fetch', fetchMock);

    await workspaceApi.listWorkspaces();

    expect(authMocks.refreshTokenApi).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0]?.[0]).toBe('/v1/workspaces');
    expect(fetchMock.mock.calls[1]?.[0]).toBe('/v1/workspaces');
    expect(fetchMock.mock.calls[0]?.[1]?.headers).toMatchObject({
      Authorization: 'Bearer access-token',
    });
    expect(fetchMock.mock.calls[1]?.[1]?.headers).toMatchObject({
      Authorization: 'Bearer new-access-token',
    });
    expect(fetchMock.mock.calls[1]?.[1]?.headers).not.toHaveProperty(
      'tenant-id',
    );
  });

  it('preserves Control API login-expired behavior after a failed refresh', async () => {
    authMocks.refreshTokenApi.mockResolvedValue({});
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response('', { status: 401 }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(workspaceApi.listWorkspaces()).rejects.toThrow(
      '__auth_expired__',
    );

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(authMocks.accessStore.setAccessToken).toHaveBeenLastCalledWith(null);
    expect(authMocks.accessStore.setLoginExpired).toHaveBeenCalledWith(true);
  });
});
