<script setup lang="ts">
import type { Conversation } from './types';

import { computed, nextTick, ref, watch } from 'vue';

import { IconifyIcon } from '@vben/icons';

const props = defineProps<{
  activeId?: string;
  conversations: Conversation[];
  open: boolean;
}>();

const emit = defineEmits<{
  openConversation: [conversation: Conversation];
  'update:open': [open: boolean];
}>();

const query = ref('');
const activeIndex = ref(0);
const inputRef = ref<HTMLInputElement | null>(null);

const filteredTasks = computed(() => {
  const q = query.value.trim().toLowerCase();
  const rows = q
    ? props.conversations.filter((item) =>
        (item.title || '新任务').toLowerCase().includes(q),
      )
    : props.conversations;
  return rows.slice(0, 12);
});

const sectionTitle = computed(() => (query.value.trim() ? '搜索结果' : '最近任务'));

watch(
  () => props.open,
  async (open) => {
    if (!open) return;
    query.value = '';
    activeIndex.value = 0;
    await nextTick();
    inputRef.value?.focus();
  },
);

watch(filteredTasks, (items) => {
  if (activeIndex.value >= items.length) {
    activeIndex.value = Math.max(0, items.length - 1);
  }
});
watch(query, () => {
  activeIndex.value = 0;
});

function close() {
  emit('update:open', false);
}

function selectTask(task?: Conversation) {
  if (!task) return;
  emit('openConversation', task);
  close();
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault();
    close();
    return;
  }
  if (event.key === 'ArrowDown') {
    event.preventDefault();
    if (filteredTasks.value.length === 0) return;
    activeIndex.value = Math.min(activeIndex.value + 1, filteredTasks.value.length - 1);
    return;
  }
  if (event.key === 'ArrowUp') {
    event.preventDefault();
    if (filteredTasks.value.length === 0) return;
    activeIndex.value = Math.max(activeIndex.value - 1, 0);
    return;
  }
  if (event.key === 'Enter') {
    event.preventDefault();
    selectTask(filteredTasks.value[activeIndex.value]);
  }
}
</script>

<template>
  <div
    v-if="open"
    class="task-search"
    role="dialog"
    aria-modal="true"
    aria-label="搜索任务"
    @mousedown.self="close"
  >
    <section class="task-search__panel" @keydown="onKeydown">
      <div class="task-search__head">
        <IconifyIcon icon="lucide:search" class="task-search__search-icon" />
        <input
          ref="inputRef"
          v-model="query"
          type="search"
          placeholder="搜索任务名称"
        />
        <button type="button" class="task-search__close" aria-label="关闭" @click="close">
          <IconifyIcon icon="lucide:x" />
        </button>
      </div>

      <div class="task-search__section">{{ sectionTitle }}</div>
      <div v-if="filteredTasks.length > 0" class="task-search__list">
        <button
          v-for="(task, index) in filteredTasks"
          :key="task.id"
          type="button"
          class="task-search__item"
          :class="{
            'task-search__item--active': index === activeIndex,
            'task-search__item--current': task.id === activeId,
          }"
          @click="selectTask(task)"
          @mouseenter="activeIndex = index"
        >
          <IconifyIcon icon="lucide:message-circle" class="task-search__item-icon" />
          <span>{{ task.title || '新任务' }}</span>
          <IconifyIcon icon="lucide:corner-down-left" class="task-search__enter" />
        </button>
      </div>
      <div v-else class="task-search__empty">暂无匹配任务</div>
    </section>
  </div>
</template>

<style scoped>
.task-search {
  position: fixed;
  inset: 0;
  z-index: 1300;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 48px;
  background: hsl(var(--background) / 0.62);
  backdrop-filter: blur(12px);
}

.task-search__panel {
  width: min(1024px, calc(100vw - 96px));
  height: min(700px, calc(100dvh - 96px));
  padding: 48px 42px;
  background: hsl(var(--background));
  border: 1px solid hsl(var(--foreground) / 0.06);
  border-radius: 28px;
  box-shadow: 0 28px 80px hsl(0 0% 0% / 0.18);
}

.task-search__head {
  display: grid;
  grid-template-columns: 28px minmax(0, 1fr) 34px;
  align-items: center;
  gap: 12px;
  height: 40px;
}

.task-search__search-icon {
  width: 22px;
  height: 22px;
  color: hsl(var(--foreground) / 0.5);
}

.task-search__head input {
  min-width: 0;
  height: 40px;
  padding: 0;
  font-size: 25px;
  font-weight: 500;
  color: hsl(var(--foreground));
  background: transparent;
  border: 0;
  outline: none;
}

.task-search__head input::placeholder {
  color: hsl(var(--foreground) / 0.42);
}

.task-search__close {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  padding: 0;
  font-size: 24px;
  color: hsl(var(--foreground));
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: 8px;
}

.task-search__close:hover {
  background: hsl(var(--foreground) / 0.06);
}

.task-search__section {
  margin: 40px 0 12px;
  font-size: 15px;
  font-weight: 600;
  color: hsl(var(--foreground) / 0.52);
}

.task-search__list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: calc(100% - 92px);
  overflow-y: auto;
}

.task-search__item {
  display: grid;
  grid-template-columns: 26px minmax(0, 1fr) 28px;
  align-items: center;
  gap: 12px;
  width: 100%;
  height: 60px;
  padding: 0 18px;
  font-size: 20px;
  color: hsl(var(--foreground));
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: 10px;
}

.task-search__item--active,
.task-search__item:hover {
  background: hsl(var(--foreground) / 0.06);
}

.task-search__item--current {
  background: hsl(var(--foreground) / 0.045);
}

.task-search__item-icon,
.task-search__enter {
  width: 20px;
  height: 20px;
  color: hsl(var(--foreground) / 0.42);
}

.task-search__item span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.task-search__enter {
  justify-self: end;
}

.task-search__empty {
  height: 60px;
  padding: 18px;
  font-size: 16px;
  color: hsl(var(--foreground) / 0.42);
  background: hsl(var(--foreground) / 0.035);
  border-radius: 10px;
}

@media (max-width: 640px) {
  .task-search {
    align-items: flex-start;
    padding: 16px;
  }

  .task-search__panel {
    width: 100%;
    height: min(560px, calc(100dvh - 32px));
    padding: 28px 22px;
    border-radius: 20px;
  }

  .task-search__head input {
    font-size: 20px;
  }

  .task-search__section {
    margin-top: 28px;
  }

  .task-search__item {
    height: 52px;
    padding: 0 12px;
    font-size: 16px;
  }
}
</style>
