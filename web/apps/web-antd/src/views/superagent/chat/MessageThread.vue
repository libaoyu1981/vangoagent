<script setup lang="ts">
// 消息流滚动容器：滚动 + 空态占位 + 回到底部浮钮，逐条渲染交给父级 #message 作用域插槽。
// scroll 不冒泡，父级关注的滚动事件经 `scrolled` emit 出去（mouseup 等冒泡事件仍走 attrs 透传到根）。
import type { ChatMsg } from './types';

import { ref, watch } from 'vue';

import { IconifyIcon } from '@vben/icons';

const props = defineProps<{
  messages: ChatMsg[];
}>();

const emit = defineEmits<{
  scrolled: [];
}>();

const listRef = ref<HTMLElement | null>(null);
// 滚动控制（scrollBottom/autoScroll）在 index.vue，经此拿真实 DOM
defineExpose({ el: listRef });

// 回到底部浮钮：滚离底部超过一屏的 1/3 时出现
const showJump = ref(false);
function onScroll() {
  const el = listRef.value;
  if (el) {
    showJump.value =
      el.scrollHeight - el.scrollTop - el.clientHeight > el.clientHeight / 3;
  }
  emit('scrolled');
}
function jumpBottom() {
  listRef.value?.scrollTo({
    top: listRef.value.scrollHeight,
    behavior: 'smooth',
  });
}

// newChat 清空消息时内容坍缩但不触发 scroll 事件，浮钮会残留在欢迎屏——随消息数归零复位
watch(
  () => props.messages.length,
  (n) => {
    if (n === 0) showJump.value = false;
  },
);
</script>

<template>
  <div class="sa-thread">
    <div
      id="sa-main"
      ref="listRef"
      class="sa-chat__list"
      tabindex="-1"
      @scroll="onScroll"
    >
      <div v-if="messages.length === 0" class="sa-chat__empty">
        <slot name="empty"></slot>
      </div>
      <template v-for="(m, i) in messages" :key="m.id">
        <slot name="message" :m="m" :i="i"></slot>
      </template>
    </div>
    <button
      v-if="showJump"
      type="button"
      class="sa-thread__jump"
      aria-label="回到底部"
      @click="jumpBottom"
    >
      <IconifyIcon icon="lucide:arrow-down" />
    </button>
  </div>
</template>

<style scoped>
.sa-thread {
  position: relative;
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
}
.sa-chat__list {
  flex: 1;
  min-height: 0;
  padding: 4px 2px;
  overflow-y: auto;
  scroll-behavior: smooth; /* 开会话/发送/新对话的跳转平滑；流式期由 autoScroll 强制即时，避免逐 token 动画堆积 */
}
/* 对话滚动区被 skip-link 聚焦时不显示大轮廓（它是滚动容器，非交互控件） */
#sa-main:focus,
#sa-main:focus-visible {
  outline: none;
}
.sa-chat__empty {
  display: flex;
  justify-content: center;
  align-items: center;
  min-height: 100%;
  padding: 64px 24px 28px;
}
/* 回到底部浮钮（D2 中性：surface 圆钮 + 细边框） */
.sa-thread__jump {
  position: absolute;
  bottom: 14px;
  left: 50%;
  z-index: 5;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  font-size: 15px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
  cursor: pointer;
  background: var(--sa-surface, hsl(var(--card)));
  border: 1px solid var(--sa-border-strong, hsl(var(--border)));
  border-radius: 50%;
  box-shadow: 0 2px 8px hsl(var(--foreground) / 0.08);
  transform: translateX(-50%);
  transition: color 0.15s, border-color 0.15s;
}
.sa-thread__jump:hover {
  color: var(--sa-text-1, hsl(var(--foreground)));
  border-color: var(--sa-accent, hsl(var(--foreground)));
}
@media (max-width: 640px) {
  .sa-chat__empty {
    padding: 34px 4px 18px;
  }
}
</style>
