<script lang="ts" setup>
import { computed } from 'vue';
import { useRouter } from 'vue-router';

import { IconifyIcon } from '@vben/icons';
import { useUserStore } from '@vben/stores';

import { PROJECT_META, PROJECTS } from '#/views/superagent/chat/config';

const router = useRouter();
const userStore = useUserStore();

const agentProjects = computed(() => {
  return PROJECTS.map((project) => {
    const meta = PROJECT_META[project.key];
    return {
      agentName: meta?.sub ?? project.sub ?? '',
      description: meta?.summary ?? meta?.welcome ?? '',
      icon: 'lucide:bot',
      logo: meta?.logo ?? '',
      path: `/agent/${project.key}`,
      projectKey: project.key,
      projectName: meta?.headline ?? project.label ?? project.key,
      version: meta?.version ?? '1.01',
    };
  });
});

const projectCountText = computed(() => `${agentProjects.value.length} 个项目`);

function go(path: string) {
  // 与菜单行为一致（Phase 0）：Agent 全屏页新开浏览器 Tab，工作台留在原地
  const opened = globalThis.open(router.resolve(path).href, '_blank', 'noopener,noreferrer');
  if (!opened) {
    // 弹窗被拦截时回退为当前页跳转,避免点击无响应
    void router.push(path);
  }
}
</script>

<template>
  <div class="ws">
    <header class="ws__header">
      <div>
        <span class="ws__eyebrow">VangoAgent Workspace</span>
        <h1>项目工作台</h1>
        <p>
          你好，{{ userStore.userInfo?.nickname || '当前用户' }}。选择项目进入对应 Agent 工作区。
        </p>
      </div>
      <span class="ws__count">{{ projectCountText }}</span>
    </header>

    <section class="ws__grid" aria-label="项目列表">
      <button
        v-for="p in agentProjects"
        :key="p.path"
        type="button"
        class="ws__card"
        :aria-label="`${p.projectName} ${p.agentName}`"
        @click="go(p.path)"
      >
        <span class="ws__logo-row">
          <span class="ws__logo">
            <img v-if="p.logo" :src="p.logo" :alt="p.projectName" />
            <IconifyIcon v-else :icon="p.icon" :width="28" />
          </span>
          <span class="ws__version">v{{ p.version }}</span>
        </span>

        <span class="ws__content">
          <span class="ws__title-row">
            <span class="ws__project">{{ p.projectName }}</span>
            <span v-if="p.agentName" class="ws__agent">{{ p.agentName }}</span>
          </span>
          <span class="ws__desc">{{ p.description }}</span>
        </span>

        <span class="ws__footer">
          <span>{{ p.projectKey }}</span>
          <IconifyIcon icon="lucide:arrow-up-right" />
        </span>
      </button>
    </section>
  </div>
</template>

<style scoped>
.ws {
  min-height: 100%;
  padding: 42px 48px 56px;
  color: hsl(var(--foreground));
  background: hsl(var(--background));
}

.ws__header {
  display: flex;
  gap: 24px;
  align-items: flex-end;
  justify-content: space-between;
  width: min(1180px, 100%);
  margin: 0 auto 28px;
}

.ws__eyebrow {
  display: block;
  margin-bottom: 10px;
  font-size: 13px;
  font-weight: 650;
  color: hsl(var(--foreground) / 46%);
}

.ws__header h1 {
  margin: 0;
  font-size: 30px;
  font-weight: 650;
  line-height: 1.18;
}

.ws__header p {
  max-width: 620px;
  margin: 10px 0 0;
  font-size: 14px;
  color: hsl(var(--foreground) / 56%);
}

.ws__count {
  display: inline-flex;
  align-items: center;
  height: 32px;
  padding: 0 12px;
  font-size: 13px;
  font-weight: 600;
  color: hsl(var(--foreground) / 58%);
  background: hsl(var(--foreground) / 4%);
  border-radius: 8px;
}

.ws__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 18px;
  width: min(1180px, 100%);
  margin: 0 auto;
}

.ws__card {
  display: flex;
  flex-direction: column;
  min-height: 218px;
  padding: 18px;
  text-align: left;
  cursor: pointer;
  background: hsl(var(--card));
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
  transition:
    border-color 0.18s,
    box-shadow 0.18s,
    transform 0.18s;
}

.ws__card:hover {
  border-color: hsl(var(--primary));
  box-shadow: 0 14px 32px hsl(0deg 0% 0% / 8%);
  transform: translateY(-1px);
}

.ws__logo-row {
  display: flex;
  gap: 16px;
  align-items: center;
  justify-content: space-between;
  min-height: 52px;
}

.ws__logo {
  display: flex;
  align-items: center;
  justify-content: center;
  min-width: 0;
  max-width: 190px;
  height: 48px;
  overflow: hidden;
  color: hsl(var(--primary));
}

.ws__logo img {
  display: block;
  max-width: 100%;
  max-height: 44px;
  object-fit: contain;
}

.ws__version {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  height: 28px;
  padding: 0 10px;
  font-size: 12px;
  font-weight: 650;
  color: hsl(var(--foreground) / 62%);
  background: hsl(var(--foreground) / 4.5%);
  border-radius: 8px;
}

.ws__content {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  margin-top: 22px;
}

.ws__title-row {
  display: flex;
  gap: 10px;
  align-items: baseline;
  min-width: 0;
}

.ws__project {
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 20px;
  font-weight: 650;
  line-height: 1.2;
  color: hsl(var(--foreground));
  white-space: nowrap;
}

.ws__agent {
  flex: 0 0 auto;
  font-size: 14px;
  font-weight: 500;
  color: hsl(var(--foreground) / 52%);
}

.ws__desc {
  display: -webkit-box;
  min-height: 42px;
  overflow: hidden;
  -webkit-line-clamp: 2;
  font-size: 14px;
  line-height: 1.55;
  color: hsl(var(--foreground) / 58%);
  -webkit-box-orient: vertical;
}

.ws__footer {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding-top: 16px;
  margin-top: auto;
  font-size: 12px;
  font-weight: 650;
  color: hsl(var(--foreground) / 42%);
}

.ws__footer svg {
  width: 18px;
  height: 18px;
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

  .ws__grid {
    grid-template-columns: 1fr;
  }

  .ws__card {
    min-height: 206px;
  }
}
</style>
