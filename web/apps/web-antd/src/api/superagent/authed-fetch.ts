import { useAccessStore } from '@vben/stores';

import { message } from 'ant-design-vue';

import { refreshTokenApi } from '#/api/core';

export interface GatewayRequestScope {
  profileKey?: string;
  project?: string;
  signal?: AbortSignal;
}

function tokenFromRefreshResponse(response: any): null | string {
  return (
    response?.data?.data?.accessToken ??
    response?.data?.accessToken ??
    response?.accessToken ??
    null
  );
}

function refreshTokenFromResponse(response: any): null | string {
  return (
    response?.data?.data?.refreshToken ??
    response?.data?.refreshToken ??
    response?.refreshToken ??
    null
  );
}

function handleAuthExpired() {
  const accessStore = useAccessStore();
  accessStore.setAccessToken(null);
  if (accessStore.isAccessChecked) {
    accessStore.setLoginExpired(true);
  } else {
    message.warning('登录已过期，请重新登录');
    globalThis.location.replace('/auth/login');
  }
}

async function refreshAccessToken(): Promise<null | string> {
  try {
    const accessStore = useAccessStore();
    const refreshToken = accessStore.refreshToken as string;
    if (!refreshToken) return null;
    const response: any = await refreshTokenApi(refreshToken);
    const nextToken = tokenFromRefreshResponse(response);
    if (!nextToken) return null;
    accessStore.setAccessToken(nextToken);
    const nextRefreshToken = refreshTokenFromResponse(response);
    if (nextRefreshToken) accessStore.setRefreshToken(nextRefreshToken);
    return nextToken;
  } catch {
    return null;
  }
}

async function ensureAccessToken(): Promise<null | string> {
  const accessStore = useAccessStore();
  return (accessStore.accessToken as null | string) || refreshAccessToken();
}

/**
 * Fetch a Gateway `/v1` resource with the existing bearer-token refresh flow.
 *
 * The path is relative to `/v1` (for example `/workspaces`). Tenant identity is
 * deliberately never accepted or forwarded here; the Gateway derives it from
 * the bearer identity.
 */
export async function authedFetch(
  path: string,
  init: RequestInit = {},
  { profileKey, project, signal }: GatewayRequestScope = {},
): Promise<Response> {
  const withAuth = (token: string): RequestInit => ({
    ...init,
    headers: {
      ...init.headers,
      Authorization: `Bearer ${token}`,
      ...(project && { 'X-Vango-Project': project }),
      ...(profileKey && { 'X-Vango-Agent-Profile': profileKey }),
    },
  });

  const token = await ensureAccessToken();
  if (!token) {
    handleAuthExpired();
    throw new Error('__auth_expired__');
  }

  let response = await fetch(`/v1${path}`, { ...withAuth(token), signal });
  if (response.status === 401) {
    const nextToken = await refreshAccessToken();
    if (!nextToken) {
      handleAuthExpired();
      throw new Error('__auth_expired__');
    }
    response = await fetch(`/v1${path}`, {
      ...withAuth(nextToken),
      signal,
    });
  }
  if (response.status === 401) handleAuthExpired();
  return response;
}
