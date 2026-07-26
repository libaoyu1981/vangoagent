// Chat 令牌自愈：chat 走裸 fetch/SSE，不经 Vben requestClient 的 401 自动刷新，这里补上
// （过期后用 refreshToken 续期 + 重试）。从 index.vue 抽出为组合式（P1 架构解耦）。
import { useRoute, useRouter } from 'vue-router';

import { LOGIN_PATH } from '@vben/constants';
import { useAccessStore } from '@vben/stores';

import { message } from 'ant-design-vue';

import { refreshTokenApi } from '#/api/core';

function tokenFromRefreshResponse(resp: any): null | string {
  return (
    resp?.data?.data?.accessToken ??
    resp?.data?.accessToken ??
    resp?.accessToken ??
    null
  );
}

function refreshTokenFromResponse(resp: any): null | string {
  return (
    resp?.data?.data?.refreshToken ??
    resp?.data?.refreshToken ??
    resp?.refreshToken ??
    null
  );
}

export function useAuth() {
  const accessStore = useAccessStore();
  const route = useRoute();
  const router = useRouter();

  function handleAuthExpired() {
    accessStore.setAccessToken(null);
    // 全屏 Agent 页（/agent/*）是脱壳裸路由，登录过期弹窗（AuthenticationLoginExpiredModal）
    // 挂在 BasicLayout 里、这里没有 —— 必须整页跳登录，带 redirect 以便登录后回跳当前会话页。
    // 判断与跳转都必须走 router：生产构建是 hash 路由（VITE_ROUTER_HISTORY=hash），
    // location.pathname 恒为 '/'，裸路径 replace 也进不了 hash router
    const isBareAgentPage = route.path.startsWith('/agent/');
    if (!isBareAgentPage && accessStore.isAccessChecked) {
      accessStore.setLoginExpired(true);
    } else {
      message.warning('登录已过期，请重新登录');
      const target = router.resolve({
        path: LOGIN_PATH,
        query: { redirect: encodeURIComponent(route.fullPath) },
      });
      globalThis.location.replace(target.href);
    }
  }

  async function refreshAccessToken(): Promise<null | string> {
    try {
      const rt = accessStore.refreshToken as string;
      if (!rt) return null;
      const resp: any = await refreshTokenApi(rt);
      const nt = tokenFromRefreshResponse(resp);
      if (nt) {
        accessStore.setAccessToken(nt);
        const nextRefreshToken = refreshTokenFromResponse(resp);
        if (nextRefreshToken) accessStore.setRefreshToken(nextRefreshToken);
        return nt;
      }
    } catch {
      /* 刷新失败 → 由调用方提示 */
    }
    return null;
  }

  async function ensureAccessToken(): Promise<null | string> {
    return (accessStore.accessToken as null | string) || refreshAccessToken();
  }

  async function authedFetch(
    url: string,
    opts: RequestInit = {},
  ): Promise<Response> {
    const mk = (tok: null | string) => ({
      ...opts,
      headers: { ...opts.headers, Authorization: `Bearer ${tok}` },
    });
    const token = await ensureAccessToken();
    if (!token) {
      handleAuthExpired();
      throw new Error('__auth_expired__');
    }
    let r = await fetch(url, mk(token));
    if (r.status === 401) {
      const nt = await refreshAccessToken();
      if (!nt) {
        handleAuthExpired();
        throw new Error('__auth_expired__');
      }
      r = await fetch(url, mk(nt));
    }
    if (r.status === 401) handleAuthExpired();
    return r;
  }

  return { authedFetch, ensureAccessToken, handleAuthExpired, refreshAccessToken };
}
