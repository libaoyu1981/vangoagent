<script lang="ts" setup>
import type {
  WorkspaceAgentDto,
  WorkspaceListResponse,
} from '#/api/superagent/workspaces';

import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';

import { IconifyIcon } from '@vben/icons';
import { useUserStore } from '@vben/stores';

import {
  COMMUNITY_PROFILE_KEYS,
  WorkspaceApiError,
  workspaceApi,
} from '#/api/superagent/workspaces';
import { PROJECT_META } from '#/views/superagent/chat/config';

type PageState = 'error' | 'loading' | 'ready';

const router = useRouter();
const userStore = useUserStore();

const pageState = ref<PageState>('loading');
const response = ref<null | WorkspaceListResponse>(null);
const loadError = ref('');
const actionNotice = ref('');
const busyAgents = ref<Record<string, boolean>>({});

let activeLoad: AbortController | undefined;

const workspace = computed(() =>
  response.value?.data.length === 1 ? response.value.data[0] : undefined,
);

const integrityIssue = computed(() => {
  const payload = response.value;
  const currentWorkspace = workspace.value;
  if (!payload || !currentWorkspace) {
    return '未找到唯一的社区工作空间。';
  }
  if (
    payload.meta.edition !== 'community' ||
    payload.meta.workspace.current !== 1 ||
    payload.meta.workspace.limit !== 1 ||
    payload.meta.enabled_agents.limit !== 3 ||
    payload.meta.allowed_profile_keys.length !==
      COMMUNITY_PROFILE_KEYS.length ||
    !COMMUNITY_PROFILE_KEYS.every(
      (key, index) => payload.meta.allowed_profile_keys[index] === key,
    )
  ) {
    return '工作空间配额或社区 Agent 目录不一致。';
  }
  if (!currentWorkspace.is_default || currentWorkspace.status !== 'active') {
    return '默认工作空间当前不可用。';
  }
  if (currentWorkspace.agents.length !== COMMUNITY_PROFILE_KEYS.length) {
    return '社区工作空间必须包含 CRM、ERP、Mall 三个 Agent。';
  }

  const seen = new Set<string>();
  for (const agent of currentWorkspace.agents) {
    if (
      !COMMUNITY_PROFILE_KEYS.includes(
        agent.profile_key as (typeof COMMUNITY_PROFILE_KEYS)[number],
      ) ||
      agent.project_id !== agent.profile_key ||
      agent.workspace_id !== currentWorkspace.workspace_id ||
      seen.has(agent.profile_key) ||
      !['disabled', 'enabled'].includes(agent.status) ||
      agent.enabled !== (agent.status === 'enabled')
    ) {
      return 'Agent 实例与社区目录不一致。';
    }
    seen.add(agent.profile_key);
  }

  const enabledCount = currentWorkspace.agents.filter(
    (agent) => agent.enabled,
  ).length;
  if (payload.meta.enabled_agents.current !== enabledCount) {
    return 'Agent 启用计数与持久状态不一致。';
  }
  return '';
});

const orderedAgents = computed(() => {
  const agents = workspace.value?.agents ?? [];
  return COMMUNITY_PROFILE_KEYS.map((profileKey) =>
    agents.find((agent) => agent.profile_key === profileKey),
  ).filter((agent): agent is WorkspaceAgentDto => Boolean(agent));
});

const enabledCount = computed(
  () => orderedAgents.value.filter((agent) => agent.enabled).length,
);

function readableLoadError(error: unknown): string {
  if (error instanceof WorkspaceApiError) return error.detail;
  if (error instanceof Error && error.message === '__auth_expired__') {
    return '登录状态已失效，请重新登录。';
  }
  return '无法连接工作空间服务，请检查网络后重试。';
}

async function loadWorkspaces() {
  activeLoad?.abort();
  const controller = new AbortController();
  activeLoad = controller;
  pageState.value = 'loading';
  loadError.value = '';
  response.value = null;

  try {
    const payload = await workspaceApi.listWorkspaces(controller.signal);
    if (controller.signal.aborted) return;
    response.value = payload;
    pageState.value = 'ready';
  } catch (error) {
    if (controller.signal.aborted) return;
    pageState.value = 'error';
    loadError.value = readableLoadError(error);
  } finally {
    if (activeLoad === controller) activeLoad = undefined;
  }
}

function agentMeta(agent: WorkspaceAgentDto) {
  const meta = PROJECT_META[agent.project_id];
  return {
    description:
      meta?.summary ?? `${agent.profile_key.toUpperCase()} 官方社区样例 Agent`,
    logo: meta?.logo ?? '',
    name: meta?.headline ?? agent.profile_key.toUpperCase(),
    role: meta?.sub ?? '官方样例',
  };
}

function enterAgent(agent: WorkspaceAgentDto) {
  if (!agent.enabled) {
    actionNotice.value = `${agent.profile_key.toUpperCase()} 已停用，请先启用后再进入。`;
    return;
  }
  const path = `/agent/${agent.project_id}`;
  const opened = globalThis.open(
    router.resolve(path).href,
    '_blank',
    'noopener,noreferrer',
  );
  if (!opened) void router.push(path);
}

function applyAgentUpdate(updated: WorkspaceAgentDto) {
  const payload = response.value;
  const currentWorkspace = workspace.value;
  if (
    !payload ||
    !currentWorkspace ||
    updated.workspace_id !== currentWorkspace.workspace_id
  ) {
    throw new WorkspaceApiError('Agent 更新响应与当前工作空间不一致。', {
      code: 'WORKSPACE_RESPONSE_INVALID',
    });
  }
  const currentAgent = currentWorkspace.agents.find(
    (agent) => agent.agent_instance_id === updated.agent_instance_id,
  );
  if (
    !currentAgent ||
    currentAgent.profile_key !== updated.profile_key ||
    currentAgent.project_id !== updated.project_id
  ) {
    throw new WorkspaceApiError('Agent 更新响应与当前实例不一致。', {
      code: 'WORKSPACE_RESPONSE_INVALID',
    });
  }

  const agents = currentWorkspace.agents.map((agent) =>
    agent.agent_instance_id === updated.agent_instance_id ? updated : agent,
  );
  response.value = {
    data: [{ ...currentWorkspace, agents }],
    meta: {
      ...payload.meta,
      enabled_agents: {
        ...payload.meta.enabled_agents,
        current: agents.filter((agent) => agent.enabled).length,
      },
    },
  };
}

async function toggleAgent(agent: WorkspaceAgentDto) {
  if (busyAgents.value[agent.agent_instance_id]) return;
  busyAgents.value = {
    ...busyAgents.value,
    [agent.agent_instance_id]: true,
  };
  actionNotice.value = '';

  try {
    const updated = await workspaceApi.setAgentEnabled({
      enabled: !agent.enabled,
      expectedVersion: agent.version,
      profileKey: agent.profile_key as (typeof COMMUNITY_PROFILE_KEYS)[number],
      workspaceId: agent.workspace_id,
    });
    applyAgentUpdate(updated);
    actionNotice.value = updated.enabled
      ? `${updated.profile_key.toUpperCase()} 已启用。`
      : `${updated.profile_key.toUpperCase()} 已停用；启用前不能进入。`;
  } catch (error) {
    if (error instanceof WorkspaceApiError && error.status === 412) {
      await loadWorkspaces();
      if (pageState.value === 'ready') {
        actionNotice.value = '状态已被其他操作更新，页面已刷新；请确认后重试。';
      }
    } else {
      actionNotice.value =
        error instanceof WorkspaceApiError
          ? error.detail
          : 'Agent 状态更新失败，请稍后重试。';
    }
  } finally {
    const next = { ...busyAgents.value };
    delete next[agent.agent_instance_id];
    busyAgents.value = next;
  }
}

onMounted(() => {
  void loadWorkspaces();
});

onBeforeUnmount(() => {
  activeLoad?.abort();
});
</script>

<template>
  <main class="ws">
    <header class="ws__header">
      <div>
        <span class="ws__eyebrow">VangoAgent Community Workspace</span>
        <h1>社区工作空间</h1>
        <p>
          你好，{{ userStore.userInfo?.nickname || '当前用户' }}。CRM、ERP、Mall
          都在同一个工作空间中。
        </p>
      </div>
      <div
        v-if="pageState === 'ready' && !integrityIssue"
        class="ws__quotas"
        aria-label="社区配额"
      >
        <span data-testid="workspace-quota">Workspace 1/1</span>
        <span data-testid="agent-quota">Agent {{ enabledCount }}/3</span>
      </div>
    </header>

    <section
      v-if="pageState === 'loading'"
      class="ws__grid"
      aria-busy="true"
      aria-label="正在加载工作空间"
      data-testid="workspace-loading"
    >
      <div v-for="index in 3" :key="index" class="ws__skeleton">
        <span class="ws__skeleton-logo" />
        <span class="ws__skeleton-line ws__skeleton-line--title" />
        <span class="ws__skeleton-line" />
        <span class="ws__skeleton-line ws__skeleton-line--short" />
      </div>
    </section>

    <section
      v-else-if="pageState === 'error'"
      class="ws__state"
      role="alert"
      data-testid="workspace-error"
    >
      <IconifyIcon icon="lucide:cloud-off" :width="28" />
      <h2>工作空间暂时无法加载</h2>
      <p>{{ loadError }}</p>
      <button type="button" class="ws__primary" @click="loadWorkspaces">
        重新加载
      </button>
    </section>

    <section
      v-else-if="integrityIssue"
      class="ws__state"
      role="alert"
      data-testid="workspace-damaged"
    >
      <IconifyIcon icon="lucide:shield-alert" :width="28" />
      <h2>工作空间状态异常</h2>
      <p>
        {{ integrityIssue }} 为避免使用错误状态，页面不会回退到静态项目列表。
      </p>
      <button type="button" class="ws__primary" @click="loadWorkspaces">
        重新检查
      </button>
    </section>

    <template v-else>
      <section class="ws__summary" aria-label="当前工作空间">
        <div>
          <span class="ws__summary-label">唯一默认工作空间</span>
          <strong>{{ workspace?.name }}</strong>
        </div>
        <span class="ws__summary-status">运行中</span>
      </section>

      <p
        v-if="actionNotice"
        class="ws__notice"
        role="status"
        data-testid="workspace-notice"
      >
        {{ actionNotice }}
      </p>

      <section class="ws__grid" aria-label="官方样例 Agent">
        <article
          v-for="agent in orderedAgents"
          :key="agent.agent_instance_id"
          class="ws__card"
          :class="{ 'ws__card--disabled': !agent.enabled }"
          :data-testid="`agent-card-${agent.profile_key}`"
        >
          <div class="ws__logo-row">
            <span class="ws__logo">
              <img
                v-if="agentMeta(agent).logo"
                :src="agentMeta(agent).logo"
                :alt="agentMeta(agent).name"
              />
              <IconifyIcon v-else icon="lucide:bot" :width="28" />
            </span>
            <span
              class="ws__status"
              :class="{ 'ws__status--disabled': !agent.enabled }"
            >
              {{ agent.enabled ? '已启用' : '已停用' }}
            </span>
          </div>

          <div class="ws__content">
            <div class="ws__title-row">
              <h2>{{ agentMeta(agent).name }}</h2>
              <span>{{ agentMeta(agent).role }}</span>
            </div>
            <p>{{ agentMeta(agent).description }}</p>
            <p v-if="!agent.enabled" class="ws__disabled-reason">
              {{
                agent.disabled_reason || '此 Agent 已停用，重新启用后才能进入。'
              }}
            </p>
          </div>

          <div class="ws__footer">
            <span>{{ agent.profile_key }} · v{{ agent.version }}</span>
            <div class="ws__actions">
              <button
                type="button"
                class="ws__secondary"
                :disabled="busyAgents[agent.agent_instance_id]"
                :data-testid="`agent-toggle-${agent.profile_key}`"
                @click="toggleAgent(agent)"
              >
                {{
                  busyAgents[agent.agent_instance_id]
                    ? '处理中…'
                    : agent.enabled
                      ? '停用 Agent'
                      : '启用 Agent'
                }}
              </button>
              <button
                type="button"
                class="ws__enter"
                :disabled="!agent.enabled"
                :aria-label="`进入 ${agentMeta(agent).name}`"
                :data-testid="`agent-enter-${agent.profile_key}`"
                @click="enterAgent(agent)"
              >
                {{ agent.enabled ? '进入' : '启用后进入' }}
                <IconifyIcon icon="lucide:arrow-up-right" />
              </button>
            </div>
          </div>
        </article>
      </section>
    </template>
  </main>
</template>

<style scoped>
.ws {
  min-height: 100%;
  padding: 42px 48px 56px;
  color: hsl(var(--foreground));
  background:
    radial-gradient(
      circle at 92% 0%,
      hsl(var(--primary) / 7%),
      transparent 34%
    ),
    hsl(var(--background));
}

.ws__header,
.ws__grid,
.ws__notice,
.ws__state,
.ws__summary {
  width: min(1180px, 100%);
  margin-right: auto;
  margin-left: auto;
}

.ws__header {
  display: flex;
  gap: 24px;
  align-items: flex-end;
  justify-content: space-between;
  margin-bottom: 28px;
}

.ws__eyebrow,
.ws__summary-label {
  display: block;
  margin-bottom: 10px;
  font-size: 12px;
  font-weight: 700;
  color: hsl(var(--primary));
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.ws__header h1 {
  margin: 0;
  font-size: 30px;
  font-weight: 680;
  line-height: 1.18;
}

.ws__header p {
  max-width: 680px;
  margin: 10px 0 0;
  font-size: 14px;
  color: hsl(var(--foreground) / 60%);
}

.ws__quotas {
  display: flex;
  flex: 0 0 auto;
  gap: 8px;
}

.ws__quotas span,
.ws__summary-status,
.ws__status {
  display: inline-flex;
  align-items: center;
  height: 30px;
  padding: 0 11px;
  font-size: 12px;
  font-weight: 700;
  color: hsl(var(--primary));
  background: hsl(var(--primary) / 9%);
  border: 1px solid hsl(var(--primary) / 15%);
  border-radius: 999px;
}

.ws__summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px 18px;
  margin-bottom: 18px;
  background: hsl(var(--card) / 86%);
  border: 1px solid hsl(var(--border));
  border-radius: 12px;
}

.ws__summary-label {
  margin-bottom: 4px;
  color: hsl(var(--foreground) / 45%);
  letter-spacing: 0.04em;
}

.ws__summary strong {
  font-size: 16px;
}

.ws__notice {
  padding: 11px 14px;
  margin-bottom: 18px;
  font-size: 13px;
  color: hsl(var(--foreground) / 74%);
  background: hsl(var(--primary) / 7%);
  border: 1px solid hsl(var(--primary) / 16%);
  border-radius: 9px;
}

.ws__grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 18px;
}

.ws__card,
.ws__skeleton {
  min-height: 260px;
  padding: 19px;
  background: hsl(var(--card));
  border: 1px solid hsl(var(--border));
  border-radius: 12px;
}

.ws__card {
  display: flex;
  flex-direction: column;
  transition:
    border-color 0.18s,
    box-shadow 0.18s,
    transform 0.18s;
}

.ws__card:hover {
  border-color: hsl(var(--primary) / 48%);
  box-shadow: 0 16px 36px hsl(0deg 0% 0% / 8%);
  transform: translateY(-1px);
}

.ws__card--disabled {
  background: hsl(var(--muted) / 35%);
}

.ws__logo-row,
.ws__footer,
.ws__actions {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}

.ws__logo {
  display: flex;
  align-items: center;
  justify-content: flex-start;
  width: 160px;
  height: 48px;
  overflow: hidden;
  color: hsl(var(--primary));
}

.ws__logo img {
  display: block;
  max-width: 100%;
  max-height: 42px;
  object-fit: contain;
}

.ws__status--disabled {
  color: hsl(var(--foreground) / 58%);
  background: hsl(var(--foreground) / 6%);
  border-color: hsl(var(--border));
}

.ws__content {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 22px;
}

.ws__title-row {
  display: flex;
  gap: 9px;
  align-items: baseline;
}

.ws__title-row h2 {
  margin: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 20px;
  font-weight: 680;
  white-space: nowrap;
}

.ws__title-row span {
  flex: 0 0 auto;
  font-size: 13px;
  color: hsl(var(--foreground) / 50%);
}

.ws__content > p {
  min-height: 43px;
  margin: 0;
  font-size: 14px;
  line-height: 1.55;
  color: hsl(var(--foreground) / 60%);
}

.ws__content .ws__disabled-reason {
  min-height: 0;
  padding: 8px 10px;
  font-size: 12px;
  color: hsl(var(--foreground) / 65%);
  background: hsl(var(--foreground) / 5%);
  border-radius: 7px;
}

.ws__footer {
  align-items: flex-end;
  padding-top: 18px;
  margin-top: auto;
  font-size: 12px;
  font-weight: 650;
  color: hsl(var(--foreground) / 44%);
}

.ws__actions {
  justify-content: flex-end;
}

.ws__enter,
.ws__primary,
.ws__secondary {
  min-height: 34px;
  padding: 0 12px;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
  border-radius: 8px;
}

.ws__enter,
.ws__primary {
  color: hsl(var(--primary-foreground));
  background: hsl(var(--primary));
  border: 1px solid hsl(var(--primary));
}

.ws__enter {
  display: inline-flex;
  gap: 6px;
  align-items: center;
}

.ws__secondary {
  color: hsl(var(--foreground) / 70%);
  background: hsl(var(--background));
  border: 1px solid hsl(var(--border));
}

.ws__enter:disabled,
.ws__secondary:disabled {
  cursor: not-allowed;
  opacity: 0.48;
}

.ws__state {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  min-height: 240px;
  padding: 34px;
  color: hsl(var(--foreground) / 68%);
  background: hsl(var(--card));
  border: 1px solid hsl(var(--border));
  border-radius: 12px;
}

.ws__state h2 {
  margin: 18px 0 6px;
  color: hsl(var(--foreground));
}

.ws__state p {
  margin: 0 0 20px;
}

.ws__skeleton {
  overflow: hidden;
}

.ws__skeleton-logo,
.ws__skeleton-line {
  display: block;
  height: 13px;
  margin-top: 15px;
  background: linear-gradient(
    90deg,
    hsl(var(--foreground) / 5%) 20%,
    hsl(var(--foreground) / 10%) 50%,
    hsl(var(--foreground) / 5%) 80%
  );
  background-size: 220% 100%;
  border-radius: 6px;
  animation: ws-pulse 1.4s infinite linear;
}

.ws__skeleton-logo {
  width: 48px;
  height: 48px;
  margin-top: 0;
}

.ws__skeleton-line--title {
  width: 46%;
  height: 20px;
  margin-top: 28px;
}

.ws__skeleton-line--short {
  width: 68%;
}

@keyframes ws-pulse {
  to {
    background-position: -220% 0;
  }
}

@media (max-width: 960px) {
  .ws__grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 720px) {
  .ws {
    padding: 28px 18px 36px;
  }

  .ws__header {
    flex-direction: column;
    align-items: flex-start;
    margin-bottom: 22px;
  }

  .ws__footer {
    flex-direction: column;
    align-items: stretch;
  }

  .ws__actions {
    justify-content: stretch;
  }

  .ws__actions button {
    flex: 1;
  }
}
</style>
