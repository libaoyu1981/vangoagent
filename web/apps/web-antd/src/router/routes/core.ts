import type { RouteRecordRaw } from 'vue-router';

import { LOGIN_PATH } from '@vben/constants';

import {
  agentChatPath,
  agentControlPath,
  isStandaloneAgentWeb,
  rootRedirectPath,
} from '#/config/agent-web';
import AuthPageLayout from '#/layouts/auth.vue';
import BasicLayout from '#/layouts/basic.vue';
import { $t } from '#/locales';
import LoginPage from '#/views/_core/authentication/login.vue';
import { DEFAULT_PROJECT, PROJECTS } from '#/views/superagent/chat/config';
import {
  isControlV2Enabled,
  isControlV2OperateEnabled,
} from '#/views/superagent/control-v2/featureFlag';
import { buildControlV2OperateRoutes } from '#/views/superagent/control-v2/routes/operate';
import { buildControlV2Routes } from '#/views/superagent/control-v2/routes/project';
import { CONTROL_ROUTE_RECORDS } from '#/views/superagent/control/controlRoutes';

/** Agent 全屏工作台合法项目段（路由正则与旧入口重定向共用） */
const AGENT_PROJECT_KEYS = PROJECTS.map((p) => p.key) as string[];

const SuperAgentControlPage = () =>
  import('#/views/superagent/control/index.vue');
const superAgentControlMeta = {
  hideInTab: isStandaloneAgentWeb,
  hideInMenu: true,
  hideSidebar: isStandaloneAgentWeb,
  hideTabbar: isStandaloneAgentWeb,
  icon: 'lucide:sliders-horizontal',
  requiresAuth: true,
  title: 'VangoAgent 控制台',
};
const superAgentControlRoutes: RouteRecordRaw[] = isControlV2Enabled()
  ? buildControlV2Routes(agentControlPath, superAgentControlMeta)
  : [
      {
        path: agentControlPath,
        name: 'SuperAgentControl',
        component: SuperAgentControlPage,
        meta: superAgentControlMeta,
      },
      ...CONTROL_ROUTE_RECORDS.map((item) => ({
        path: `${agentControlPath}/${item.pathSuffix}`,
        name: item.name,
        component: SuperAgentControlPage,
        meta: {
          ...superAgentControlMeta,
          ...item.meta,
        },
      })),
    ];

/**
 * P2x-R0 平台 Operate（独立 OperateShell）：仅在新 flag
 * VITE_CONTROL_V2_OPERATE_ENABLED 开启时挂载，默认关闭时为空数组，
 * 与本批前的路由逐字节等价。不复用 ProjectControlShell，平台聚合不混入项目页。
 */
const AGENT_OPERATE_PATH = '/superagent/operate';
const superAgentOperateMeta = {
  hideInTab: isStandaloneAgentWeb,
  hideInMenu: true,
  hideSidebar: isStandaloneAgentWeb,
  hideTabbar: isStandaloneAgentWeb,
  icon: 'lucide:layout-dashboard',
  requiresAuth: true,
  title: 'VangoAgent 平台 Operate',
};
const superAgentOperateRoutes: RouteRecordRaw[] = isControlV2OperateEnabled()
  ? buildControlV2OperateRoutes(AGENT_OPERATE_PATH, superAgentOperateMeta)
  : [];

/** 全局404页面 */
const fallbackNotFoundRoute: RouteRecordRaw = {
  component: () => import('#/views/_core/fallback/not-found.vue'),
  meta: {
    hideInBreadcrumb: true,
    hideInMenu: true,
    hideInTab: true,
    title: '404',
  },
  name: 'FallbackNotFound',
  path: '/:path(.*)*',
};

/** 基本路由，这些路由是必须存在的 */
const coreRoutes: RouteRecordRaw[] = [
  /**
   * 根路由
   * 使用基础布局，作为所有页面的父级容器，子级就不必配置BasicLayout。
   * 此路由必须存在，且不应修改
   */
  {
    component: BasicLayout,
    meta: {
      hideInBreadcrumb: true,
      title: 'Root',
    },
    name: 'Root',
    path: '/',
    redirect: rootRedirectPath,
    children: [
      {
        path: agentChatPath,
        name: 'SuperAgentChat',
        // 旧入口收敛（Phase 0）：/superagent/chat?project=x → /agent/x。
        // 保住历史书签与控制台 openChat 回跳；profile_key 等其余 query 透传。
        redirect: (to) => {
          const query = { ...to.query };
          const rawProject = query.project;
          const project =
            typeof rawProject === 'string' &&
            AGENT_PROJECT_KEYS.includes(rawProject)
              ? rawProject
              : DEFAULT_PROJECT;
          delete query.project;
          return { path: `/agent/${project}`, query };
        },
        meta: {
          hideInMenu: true,
          hideInTab: true,
          title: 'VangoAgent 对话',
        },
      },
      ...superAgentControlRoutes,
      ...superAgentOperateRoutes,
    ],
  },
  {
    component: AuthPageLayout,
    meta: {
      hideInTab: true,
      title: 'Authentication',
    },
    name: 'Authentication',
    path: '/auth',
    redirect: LOGIN_PATH,
    children: [
      {
        name: 'Login',
        path: 'login',
        component: LoginPage,
        meta: {
          title: $t('page.auth.login'),
        },
      },
      {
        name: 'CodeLogin',
        path: 'code-login',
        component: () => import('#/views/_core/authentication/code-login.vue'),
        meta: {
          title: $t('page.auth.codeLogin'),
        },
      },
      {
        name: 'QrCodeLogin',
        path: 'qrcode-login',
        component: () =>
          import('#/views/_core/authentication/qrcode-login.vue'),
        meta: {
          title: $t('page.auth.qrcodeLogin'),
        },
      },
      {
        name: 'ForgetPassword',
        path: 'forget-password',
        component: () =>
          import('#/views/_core/authentication/forget-password.vue'),
        meta: {
          title: $t('page.auth.forgetPassword'),
        },
      },
      {
        name: 'Register',
        path: 'register',
        component: () => import('#/views/_core/authentication/register.vue'),
        meta: {
          title: $t('page.auth.register'),
        },
      },
      {
        name: 'SocialLogin',
        path: 'social-login',
        component: () =>
          import('#/views/_core/authentication/social-login.vue'),
        meta: {
          title: $t('page.auth.login'),
        },
      },
      {
        name: 'SSOLogin',
        path: 'sso-login',
        component: () => import('#/views/_core/authentication/sso-login.vue'),
        meta: {
          title: $t('page.auth.login'),
        },
      },
    ],
  },
  /**
   * Agent 全屏工作台（Phase 0 脱壳）：从管理壳菜单新开浏览器 Tab 打开，
   * 顶级裸路由不套 BasicLayout。project 编进 path ——
   * openRouteInNewWindow 不携带 meta.query，不能依赖 query 识别项目。
   */
  {
    component: () => import('#/views/superagent/chat/index.vue'),
    meta: {
      hideInBreadcrumb: true,
      hideInMenu: true,
      hideInTab: true,
      requiresAuth: true,
      title: '智能助手',
    },
    name: 'AgentFullscreen',
    path: `/agent/:project(${AGENT_PROJECT_KEYS.join('|')})`,
  },
  /**
   * 用于 bpm 移动端流程表单 web-view 的嵌入
   */
  {
    component: () => import('#/views/bpm/form/mobile/index.vue'),
    meta: {
      hideInBreadcrumb: true,
      hideInMenu: true,
      hideInTab: true,
      ignoreAccess: true,
      title: '移动端流程表单展示',
    },
    name: 'BpmMobileFormPreview',
    path: '/bpm/mobile/form-preview',
  },
];

export { coreRoutes, fallbackNotFoundRoute };
