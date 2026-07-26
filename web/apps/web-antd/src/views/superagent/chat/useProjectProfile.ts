// Chat 项目（=租户/能力域）与 Agent Profile：状态、派生元数据、路由同步与档案加载。
// 从 index.vue 抽出为组合式（P1 架构解耦）。
// Phase 0 脱壳后：project 是纯路由派生的内存态（/agent/:project），不再 localStorage 持久化——
// 多浏览器 Tab 并开不同项目时 useStorage 的跨 Tab 同步会把彼此的 project 改错（串扰）。
// “记住上次项目”由菜单直达 /agent/:project 取代。
import type { RouteLocationNormalizedLoaded } from 'vue-router';

import type { AgentProfile, ProjectMeta } from './types';

import { computed, ref } from 'vue';

import { useStorage } from '@vueuse/core';

import { apiJson } from './api';
import { DEFAULT_PROJECT, PROJECT_META } from './config';

type Fetcher = (url: string, opts?: RequestInit) => Promise<Response>;

export function useProjectProfile(deps: {
  authedFetch: Fetcher;
  route: RouteLocationNormalizedLoaded;
}) {
  const { authedFetch, route } = deps;

  function routeProject() {
    // 全屏裸路由 /agent/:project 优先（openRouteInNewWindow 不带 query，项目必须编进 path）
    const paramProject = route.params?.project;
    if (typeof paramProject === 'string' && paramProject.trim())
      return paramProject.trim();
    const queryProject = route.query.project;
    if (typeof queryProject === 'string' && queryProject.trim())
      return queryProject.trim();
    // 旧路由名兜底：/vangoagent/* 已改 redirect 到 /agent/*，此分支仅防御性保留
    if (route.name === 'VangoAgentYanchang') return 'yanchang';
    if (route.name === 'VangoAgentBiao') return 'biao';
    if (route.name === 'VangoAgentJianyan') return 'jianyan';
    if (route.name === 'VangoAgentBaixingle') return 'baixingle';
    if (route.name === 'VangoAgentCrm') return 'crm';
    if (route.name === 'VangoAgentErp') return 'erp';
    if (route.name === 'VangoAgentMall') return 'mall';
    return '';
  }

  const initialProject = routeProject();
  const project = ref(
    PROJECT_META[initialProject] ? initialProject : DEFAULT_PROJECT,
  );

  // profile 选择按项目分桶存储，并关闭 vueuse 跨 Tab storage 同步（防串扰）。
  // key 是响应式的（vueuse 支持函数 key）：同名路由 /agent/x → /agent/y 复用组件时自动换桶
  const profileKey = useStorage(
    () => `sa-profile-key:${project.value}`,
    '',
    undefined,
    { listenToStorageChanges: false },
  );
  const profiles = ref<AgentProfile[]>([]);
  const DEFAULT_PROJECT_META = PROJECT_META[DEFAULT_PROJECT] as ProjectMeta;
  const projectSub = computed(
    () => PROJECT_META[project.value]?.sub ?? DEFAULT_PROJECT_META.sub,
  );
  const projectVersion = computed(
    () =>
      PROJECT_META[project.value]?.version ??
      DEFAULT_PROJECT_META.version ??
      '',
  );
  const projectHeadline = computed(
    () => PROJECT_META[project.value]?.headline ?? DEFAULT_PROJECT_META.headline,
  );
  const projectLogo = computed(
    () => PROJECT_META[project.value]?.logo ?? '',
  );
  const projectWelcome = computed(
    () => PROJECT_META[project.value]?.welcome ?? DEFAULT_PROJECT_META.welcome,
  );
  const projectCapabilities = computed(
    () =>
      PROJECT_META[project.value]?.capabilities ??
      DEFAULT_PROJECT_META.capabilities,
  );
  const guideItems = computed(
    () => PROJECT_META[project.value]?.guide ?? DEFAULT_PROJECT_META.guide,
  );
  const availableProfiles = computed(() =>
    profiles.value.filter(
      (p) => p.project_code === project.value && p.available !== false,
    ),
  );

  function migrateDefaultProject() {
    // Phase 0 之后 project 不持久化，旧迁移逻辑退役：只保留非法值兜底（index.vue 调用点不变），
    // 并清掉本页遗留的 localStorage key。
    // 注意不能清 'sa-profile-key'：控制台（useSuperAgentControlData）仍在用这个未分桶 key，
    // 且其 useStorage 默认监听跨 Tab storage 事件，清了会实时重置控制台的 profile 过滤。
    if (!PROJECT_META[project.value]) project.value = DEFAULT_PROJECT;
    globalThis.localStorage?.removeItem('sa-project');
    globalThis.localStorage?.removeItem('sa-project-default-version');
  }

  function applyRouteFilters() {
    const queryProfile = route.query.profile_key;
    const nextProject = routeProject();
    let changed = false;
    const projectChanged = !!nextProject && project.value !== nextProject;
    if (projectChanged) {
      project.value = nextProject;
      changed = true;
      if (typeof queryProfile !== 'string') {
        profileKey.value = '';
      }
    }
    if (typeof queryProfile === 'string' && profileKey.value !== queryProfile) {
      profileKey.value = queryProfile;
      changed = true;
    }
    return changed;
  }

  function normalizeProfileForProject() {
    if (!profileKey.value) return;
    const ok = profiles.value.some(
      (p) =>
        p.key === profileKey.value &&
        p.project_code === project.value &&
        p.available !== false,
    );
    if (!ok) profileKey.value = '';
  }

  async function loadProfiles() {
    const res = await apiJson(
      authedFetch,
      '/agent/profiles',
      project.value,
      profileKey.value,
    );
    profiles.value = res.data || [];
    normalizeProfileForProject();
  }

  return {
    applyRouteFilters,
    availableProfiles,
    guideItems,
    loadProfiles,
    migrateDefaultProject,
    profileKey,
    profiles,
    project,
    projectCapabilities,
    projectHeadline,
    projectLogo,
    projectSub,
    projectVersion,
    projectWelcome,
  };
}
