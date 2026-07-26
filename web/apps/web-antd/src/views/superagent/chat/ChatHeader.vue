<script setup lang="ts">
// 薄顶栏：汉堡（移动端开抽屉/桌面折叠会话栏）+ 品牌 + 项目副标题 + 本轮统计 + 控制台/任务面板。
import { computed } from 'vue';

import { IconifyIcon } from '@vben/icons';

const props = defineProps<{
  isMobile: boolean;
  lastTurnStats?: null | { secs: number | string; tools: number };
  projectLogo?: string;
  projectSub: string;
  projectTitle: string;
  projectVersion?: string;
  taskPanelOpen?: boolean;
}>();

const projectSubLabel = computed(() =>
  [props.projectSub, props.projectVersion].filter(Boolean).join(' '),
);

const emit = defineEmits<{
  openConsole: [];
  openJobs: [];
  openNav: [];
  openTasks: [];
  toggleTaskPanel: [];
}>();
</script>

<template>
  <header class="sa-chat__bar">
    <div class="sa-chat__brand">
      <button
        v-if="isMobile"
        type="button"
        class="sa-burger"
        aria-label="打开侧边栏"
        @click="emit('openNav')"
      >
        <IconifyIcon icon="lucide:menu" />
      </button>
      <template v-if="isMobile">
        <span v-if="projectLogo" class="sa-chat__project-logo">
          <img :src="projectLogo" :alt="projectTitle" />
        </span>
        <span v-else class="sa-chat__project-name">{{ projectTitle }}</span>
        <span class="sa-chat__sub">{{ projectSubLabel }}</span>
      </template>
    </div>
    <div class="sa-chat__status">
      <span v-if="lastTurnStats" class="sa-chat__stat">
        {{ lastTurnStats.tools }} 工具 · {{ lastTurnStats.secs }}s
      </span>
      <button
        type="button"
        class="sa-chat__control"
        title="定时任务"
        @click="emit('openTasks')"
      >
        <IconifyIcon icon="lucide:alarm-clock" />
      </button>
      <button
        type="button"
        class="sa-chat__control"
        title="后台任务"
        @click="emit('openJobs')"
      >
        <IconifyIcon icon="lucide:activity" />
      </button>
      <button
        type="button"
        class="sa-chat__control"
        title="打开 VangoAgent 控制台"
        @click="emit('openConsole')"
      >
        <IconifyIcon icon="lucide:panel-top-open" />
      </button>
      <button
        type="button"
        class="sa-chat__panel-toggle"
        :class="{ 'sa-chat__panel-toggle--active': taskPanelOpen }"
        title="任务面板"
        @click="emit('toggleTaskPanel')"
      >
        <IconifyIcon :icon="taskPanelOpen ? 'lucide:panel-right-close' : 'lucide:panel-right-open'" />
      </button>
    </div>
  </header>
</template>

<style scoped>
.sa-chat__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 12px;
}
.sa-burger {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  padding: 0;
  margin-right: 2px;
  font-size: 18px;
  line-height: 1;
  color: hsl(var(--foreground));
  cursor: pointer;
  background: none;
  border: none;
  border-radius: 8px;
}
.sa-burger:hover {
  background: hsl(var(--foreground) / 0.06);
}
.sa-chat__brand {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 16px;
  font-weight: 600;
}
@media (min-width: 641px) {
  .sa-chat__brand > * {
    display: none;
  }
  .sa-chat__control {
    display: none;
  }
}
.sa-chat__project-logo {
  display: inline-flex;
  align-items: center;
  justify-content: flex-start;
  width: 96px;
  height: 24px;
  overflow: hidden;
}
.sa-chat__project-logo img {
  display: block;
  max-width: 96px;
  max-height: 24px;
  object-fit: contain;
}
.sa-chat__project-name {
  max-width: 120px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sa-chat__sub {
  font-size: 12px;
  font-weight: 400;
  color: hsl(var(--muted-foreground));
}
.sa-chat__status {
  display: flex;
  flex: 0 0 auto;
  gap: 10px;
  align-items: center;
}
.sa-chat__control {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  color: hsl(var(--muted-foreground));
  cursor: pointer;
  background: none;
  border: 1px solid hsl(var(--border));
  border-radius: 6px;
}
.sa-chat__control:hover {
  color: hsl(var(--primary));
  border-color: hsl(var(--primary));
}
.sa-chat__panel-toggle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  color: hsl(var(--muted-foreground));
  cursor: pointer;
  background: hsl(var(--muted) / 0.4);
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
}
.sa-chat__panel-toggle:hover,
.sa-chat__panel-toggle--active {
  color: hsl(var(--foreground));
  background: hsl(var(--muted) / 0.78);
  border-color: hsl(var(--primary) / 0.26);
}
.sa-chat__stat {
  font-size: 12px;
  color: hsl(var(--muted-foreground));
}
@media (max-width: 640px) {
  .sa-chat__bar {
    align-items: flex-start;
    gap: 10px;
  }
  .sa-chat__status {
    width: 100%;
    flex-wrap: wrap;
    justify-content: flex-end;
  }
}
</style>
