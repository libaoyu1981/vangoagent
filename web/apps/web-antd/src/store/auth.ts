import type {
  AppRouteRecordRaw,
  AuthPermissionInfo,
  Recordable,
  UserInfo,
} from '@vben/types';

import type { AuthApi } from '#/api';

import { ref } from 'vue';
import { useRouter } from 'vue-router';

import { LOGIN_PATH } from '@vben/constants';
import { resetAllStores, useAccessStore, useUserStore } from '@vben/stores';

import { notification } from 'ant-design-vue';
import { defineStore } from 'pinia';

import {
  getAuthPermissionInfoApi,
  loginApi,
  logoutApi,
  register,
  smsLogin,
  socialLogin,
} from '#/api';
import { agentHomePath } from '#/config/agent-web';
import { $t } from '#/locales';

const hiddenProjectMenuTitles = new Set(['Agrinex 合规平台']);

function normalizeMenuText(value: unknown) {
  return String(value ?? '')
    .replace(/\s+/g, ' ')
    .trim();
}

function shouldHideProjectMenu(menu: AppRouteRecordRaw) {
  const title = normalizeMenuText(menu.meta?.title);
  if (hiddenProjectMenuTitles.has(title)) {
    return true;
  }

  const routeIdentity = [
    menu.name,
    menu.path,
    menu.componentName,
    menu.component,
  ]
    .map((item) => normalizeMenuText(item).toLowerCase())
    .join(' ');

  return routeIdentity.includes('agrinex');
}

function filterHiddenProjectMenus(menus: AppRouteRecordRaw[] = []) {
  return menus.reduce<AppRouteRecordRaw[]>((visibleMenus, menu) => {
    if (shouldHideProjectMenu(menu)) {
      return visibleMenus;
    }

    visibleMenus.push(
      menu.children
        ? { ...menu, children: filterHiddenProjectMenus(menu.children) }
        : menu,
    );
    return visibleMenus;
  }, []);
}

function isLocalControlV2FallbackAllowed() {
  if (!import.meta.env.DEV || typeof window === 'undefined') return false;
  return window.location.pathname.startsWith('/superagent/control');
}

function localControlV2PermissionInfo(): AuthPermissionInfo {
  return {
    menus: [],
    permissions: ['*'],
    roles: ['admin'],
    user: {
      avatar: '',
      homePath: agentHomePath,
      nickname: 'Local Dev',
      userId: '1',
      username: 'local-dev',
    },
  };
}

export const useAuthStore = defineStore('auth', () => {
  const accessStore = useAccessStore();
  const userStore = useUserStore();
  const router = useRouter();

  const loginLoading = ref(false);

  /**
   * 异步处理登录操作
   * Asynchronously handle the login process
   * @param type 登录类型
   * @param params 登录表单数据
   * @param onSuccess 登录成功后的回调函数
   */
  async function authLogin(
    type: 'mobile' | 'register' | 'social' | 'username',
    params: Recordable<any>,
    onSuccess?: () => Promise<void> | void,
  ) {
    // 异步处理用户登录操作并获取 accessToken
    let userInfo: null | UserInfo = null;
    try {
      let loginResult: AuthApi.LoginResult;
      loginLoading.value = true;
      switch (type) {
        case 'mobile': {
          loginResult = await smsLogin(params as AuthApi.SmsLoginParams);
          break;
        }
        case 'register': {
          loginResult = await register(params as AuthApi.RegisterParams);
          break;
        }
        case 'social': {
          loginResult = await socialLogin(params as AuthApi.SocialLoginParams);
          break;
        }
        default: {
          loginResult = await loginApi(params);
        }
      }
      const { accessToken, refreshToken } = loginResult;

      // 如果成功获取到 accessToken
      if (accessToken) {
        accessStore.setAccessToken(accessToken);
        accessStore.setRefreshToken(refreshToken);

        // 获取用户信息并存储到 userStore、accessStore 中
        // TODO @芋艿：清理掉 accessCodes 相关的逻辑
        // const [fetchUserInfoResult, accessCodes] = await Promise.all([
        //   fetchUserInfo(),
        //   // getAccessCodesApi(),
        // ]);
        const fetchUserInfoResult = await fetchUserInfo();

        userInfo = fetchUserInfoResult.user;

        const wasLoginExpired = accessStore.loginExpired;
        if (wasLoginExpired) {
          accessStore.setLoginExpired(false);
        }
        if (!wasLoginExpired || router.currentRoute.value.path === LOGIN_PATH) {
          // oxlint-disable-next-line no-unused-expressions
          onSuccess
            ? await onSuccess?.()
            : await router.push(agentHomePath);
        }

        if (userInfo?.nickname) {
          notification.success({
            description: `${$t('authentication.loginSuccessDesc')}:${userInfo?.nickname}`,
            duration: 3,
            message: $t('authentication.loginSuccess'),
          });
        }
      }
    } finally {
      loginLoading.value = false;
    }

    return {
      userInfo,
    };
  }

  async function logout(redirect: boolean = true) {
    try {
      const accessToken = accessStore.accessToken as string;
      if (accessToken) {
        await logoutApi(accessToken);
      }
    } catch {
      // 不做任何处理
    }
    resetAllStores();
    accessStore.setLoginExpired(false);

    // 回登录页带上当前路由地址
    await router.replace({
      path: LOGIN_PATH,
      query: redirect
        ? {
            redirect: encodeURIComponent(router.currentRoute.value.fullPath),
          }
        : {},
    });
  }

  async function fetchUserInfo() {
    // 加载
    // eslint-disable-next-line no-useless-assignment
    let authPermissionInfo: AuthPermissionInfo | null = null;
    if (isLocalControlV2FallbackAllowed()) {
      authPermissionInfo = localControlV2PermissionInfo();
    } else {
      authPermissionInfo = await getAuthPermissionInfoApi();
    }
    // userStore
    userStore.setUserInfo(authPermissionInfo.user);
    userStore.setUserRoles(authPermissionInfo.roles);
    const menus = filterHiddenProjectMenus(authPermissionInfo.menus);
    accessStore.setAccessMenus(menus);
    accessStore.setAccessCodes(authPermissionInfo.permissions);
    return { ...authPermissionInfo, menus };
  }

  function $reset() {
    loginLoading.value = false;
  }

  return {
    $reset,
    authLogin,
    fetchUserInfo,
    loginLoading,
    logout,
  };
});
