<script setup lang="ts">
// 执行过程折叠时间线（对标 ArkClaw"思考执行结束 ▾"）：thinking + 工具调用收进一个
// 可折叠区，流式中自动展开并显示进行态，结束后自动收起还正文以清爽。
// 工具卡（ToolCard）原样内嵌，能力零删减；错误时收起态外露常驻重试入口。
// 计划卡/磅单卡是业务产物，不进时间线（见 MessageItem）。
import type { ChatMsg } from './types';

import { computed, ref, watch } from 'vue';

import { IconifyIcon } from '@vben/icons';

import { hasSteps, toolSteps } from './message';
import ToolCard from './ToolCard.vue';

const props = defineProps<{
  m: ChatMsg;
  retryable: boolean;
  streaming: boolean;
}>();

const emit = defineEmits<{
  regenerate: [];
  trace: [runId?: string];
}>();

// 流式中自动展开跟随，结束自动收起；此后用户可自由开合
const expanded = ref(props.streaming);
watch(
  () => props.streaming,
  (s) => {
    expanded.value = s;
  },
);

// 一律基于过滤后的分组（yc_record_plan 由计划卡单独渲染，不计入时间线的计数/错误/步数）
const groups = computed(() => toolSteps(props.m));
const toolCount = computed(() =>
  groups.value.reduce((n, g) => n + g.tools.length, 0),
);
const curStep = computed(() => groups.value.at(-1)?.step ?? 1);
const hasError = computed(() =>
  groups.value.some((g) => g.tools.some((t) => t.status === 'error')),
);

const headText = computed(() => {
  if (props.streaming) {
    if (toolCount.value === 0) return '思考中…';
    return curStep.value > 1
      ? `正在思考与执行 · 第 ${curStep.value} 步…`
      : '正在思考与执行…';
  }
  if (toolCount.value === 0) return '思考完成';
  const secs = props.m.stats?.secs;
  return `思考执行结束 · ${toolCount.value} 个工具${secs ? ` · ${secs}s` : ''}`;
});
</script>

<template>
  <div class="sa-exec">
    <button
      type="button"
      class="sa-exec__head"
      :class="{ 'sa-exec__head--err': hasError && !streaming }"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      <span v-if="streaming" class="sa-exec__spin" aria-hidden="true"></span>
      <IconifyIcon
        v-else
        class="sa-exec__chev"
        :icon="expanded ? 'lucide:chevron-down' : 'lucide:chevron-right'"
      />
      <span>{{ headText }}</span>
      <span v-if="hasError && !streaming" class="sa-exec__errmark" title="有工具执行失败">⚠</span>
    </button>
    <div v-show="expanded" class="sa-exec__body">
      <details v-if="m.reasoning" class="sa-exec__think" :open="streaming">
        <summary class="sa-exec__think-sum">
          <IconifyIcon icon="lucide:brain" class="sa-exec__think-icon" />
          思考过程
        </summary>
        <div class="sa-exec__think-body">{{ m.reasoning }}</div>
      </details>
      <template v-for="g in groups" :key="g.step">
        <div v-if="hasSteps(m)" class="sa-exec__step">步骤 {{ g.step }}</div>
        <ToolCard
          v-for="t in g.tools"
          :key="m.tools.indexOf(t)"
          :tool="t"
          :retryable="retryable"
          @retry="emit('regenerate')"
          @trace="emit('trace', t.runId)"
        />
      </template>
    </div>
    <!-- 错误时收起态也要有重试入口（不能藏在折叠里） -->
    <button
      v-if="hasError && retryable && !streaming && !expanded"
      type="button"
      class="sa-exec__retry"
      @click="emit('regenerate')"
    >
      ↻ 有工具执行失败 · 重试本轮
    </button>
  </div>
</template>

<style scoped>
.sa-exec {
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-items: flex-start;
}
.sa-exec__head {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  padding: 2px 4px 2px 0;
  font-size: 13px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
  cursor: pointer;
  background: none;
  border: none;
  transition: color 0.15s;
}
.sa-exec__head:hover {
  color: var(--sa-text-1, hsl(var(--foreground)));
}
.sa-exec__head--err {
  color: hsl(var(--destructive, 0 70% 50%));
}
.sa-exec__chev {
  width: 14px;
  height: 14px;
}
.sa-exec__errmark {
  font-size: 12px;
}
/* 流式进行态 spinner（尊重 reduced-motion） */
.sa-exec__spin {
  width: 12px;
  height: 12px;
  border: 1.5px solid var(--sa-border-strong, hsl(var(--border)));
  border-top-color: var(--sa-text-2, hsl(var(--muted-foreground)));
  border-radius: 50%;
}
@media (prefers-reduced-motion: no-preference) {
  .sa-exec__spin {
    animation: sa-exec-spin 0.9s linear infinite;
  }
}
@keyframes sa-exec-spin {
  to {
    transform: rotate(360deg);
  }
}
/* 展开体：左侧引导线的时间线容器 */
.sa-exec__body {
  display: flex;
  flex-direction: column;
  gap: 6px;
  align-items: flex-start;
  width: 100%;
  padding-left: 10px;
  border-left: 2px solid var(--sa-border, hsl(var(--border)));
}
.sa-exec__step {
  margin-top: 2px;
  font-size: 11px;
  font-weight: 600;
  color: var(--sa-text-3, hsl(var(--muted-foreground)));
}
.sa-exec__think {
  width: 100%;
}
.sa-exec__think-sum {
  display: inline-flex;
  gap: 5px;
  align-items: center;
  font-size: 12px;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
  cursor: pointer;
}
.sa-exec__think-icon {
  width: 13px;
  height: 13px;
}
.sa-exec__think-body {
  padding: 4px 0 4px 18px;
  margin-top: 4px;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--sa-text-2, hsl(var(--muted-foreground)));
  white-space: pre-wrap;
}
.sa-exec__retry {
  padding: 3px 10px;
  font-size: 12px;
  color: hsl(var(--destructive, 0 70% 50%));
  cursor: pointer;
  background: hsl(var(--destructive, 0 70% 50%) / 0.06);
  border: 1px solid hsl(var(--destructive, 0 70% 50%) / 0.35);
  border-radius: var(--sa-r-s, 8px);
}
.sa-exec__retry:hover {
  background: hsl(var(--destructive, 0 70% 50%) / 0.12);
}
</style>
